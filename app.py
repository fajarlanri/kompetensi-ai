
import os, io, json, csv, html, math
from pathlib import Path
from typing import List
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pypdf import PdfReader
from docx import Document
from openai import OpenAI

BASE=Path(__file__).parent
app=FastAPI(title="KOMPETENSI.AI V5 — HCDP Planner", version="5.0")

def extract_pdf(data):
    r=PdfReader(io.BytesIO(data))
    return "\n".join((p.extract_text() or "") for p in r.pages)

def extract_docx(data):
    d=Document(io.BytesIO(data)); out=[]
    for p in d.paragraphs:
        if p.text.strip(): out.append(p.text)
    for t in d.tables:
        for row in t.rows:
            out.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(out)

def extract(name,data):
    ext=Path(name).suffix.lower()
    if ext==".pdf": return extract_pdf(data)
    if ext==".docx": return extract_docx(data)
    raise ValueError("Format harus PDF atau DOCX.")

SYSTEM=r"""Anda adalah engine Strategic Competency Intelligence dan HCDP Planner untuk instansi pemerintah Indonesia.

INPUT:
A) Renstra/LKjIP/LAKIP = strategi, sasaran, indikator, target, realisasi, masalah, evaluasi.
B) Peta Jabatan = jabatan/fungsi yang benar-benar tersedia.

TUJUAN:
Turunkan kebutuhan kompetensi organisasi menjadi tepat 8 prioritas, target jabatan berbasis Peta Jabatan, lalu rencana pengembangan kompetensi 5 tahun.

ATURAN WAJIB:
1. Tepat 8 prioritas.
2. Jangan mengarang evidence, angka, jabatan, jumlah pegawai, atau target.
3. Setiap prioritas wajib punya evidence_trace dari dokumen strategi/kinerja.
4. Bedakan performance gap, root cause, competency gap, dan development need.
5. Target jabatan hanya boleh menggunakan jabatan yang ditemukan pada Peta Jabatan. Jika Peta Jabatan tidak memuat jabatan yang cocok, gunakan "Tidak ditemukan dalam Peta Jabatan — perlu validasi", bukan mengarang.
6. Data conflict harus dicatat pada data_quality_alerts, jangan diam-diam memilih salah satu.
7. Priority score: Impact 35%, Urgency 25%, Reach 20%, Feasibility 20%. Input 1-5. Server akan menghitung ulang skor.
8. Urgency 5 berarti perlu intervensi paling awal.
9. HCDP horizon adalah 5 tahun mulai 2027 sampai 2031.
10. Rencana waktu harus mempertimbangkan urgency dan priority_score. Prioritas sangat tinggi ditempatkan lebih awal; penguatan/refresher dapat muncul pada tahun berikutnya.
11. Jumlah peserta adalah ESTIMASI PERENCANAAN. Jika jumlah target dari Peta Jabatan tersedia, gunakan itu. Jika tidak tersedia, jangan mengarang jumlah pegawai; set target_population_count null dan participant_estimate null.
12. Jika target_population_count tersedia, gunakan coverage rate yang masuk akal dan jelaskan basisnya. Jangan mengklaim angka sebagai data aktual jika hanya estimasi.
13. Kapasitas kelas default 30 peserta/batch. Jika tidak ada parameter organisasi, gunakan 30 dan tandai sebagai asumsi.
14. Development mode harus dapat berupa training, coaching, mentoring, assignment, project-based learning, community of practice, microlearning, job enrichment/rotation, knowledge sharing, supervision, certification, atau kombinasi.
15. Recommended month adalah rekomendasi perencanaan, bukan fakta.
16. Gunakan Bahasa Indonesia formal-operasional.

KELUARKAN JSON VALID:
{
"executive_summary":"",
"data_quality_alerts":[{"severity":"high|medium|low","issue":"","sources":[],"recommended_action":""}],
"strategic_context":[{"objective":"","indicator":"","target":"","realization":"","gap":"","evidence_trace":[{"source_document":"","evidence_text":""}]}],
"planning_assumptions":{"horizon_start":2027,"horizon_end":2031,"class_capacity":30,"assumption_notes":[]},
"priorities":[{
"rank":1,"competency":"","type":"","competency_description":"","strategic_link":"","performance_gap":"","root_cause":"","competency_gap":"",
"evidence_trace":[{"source_document":"","evidence_text":""}],
"evidence_status":"strong|moderate|weak","confidence":"high|medium|low",
"impact":1,"urgency":1,"reach":1,"feasibility":1,
"target_roles":[{"role":"","source_document":"","evidence_text":""}],
"target_population_count":null,
"development_need":"",
"development_strategy":[{"method":"","activity":"","duration":"","output":"","success_indicator":""}],
"hcdp_plan":[
{"year":2027,"month":"Maret","phase":"initial","coverage_rate":0.5,"participant_estimate":null,"batch_estimate":null,"rationale":""},
{"year":2028,"month":"Juni","phase":"expansion","coverage_rate":0.0,"participant_estimate":null,"batch_estimate":null,"rationale":""},
{"year":2029,"month":"Juli","phase":"reinforcement","coverage_rate":0.0,"participant_estimate":null,"batch_estimate":null,"rationale":""},
{"year":2030,"month":"Agustus","phase":"refreshment","coverage_rate":0.0,"participant_estimate":null,"batch_estimate":null,"rationale":""},
{"year":2031,"month":"September","phase":"evaluation","coverage_rate":0.0,"participant_estimate":null,"batch_estimate":null,"rationale":""}
]
}],
"cross_cutting_recommendations":[],
"limitations":[]
}
"""

def score(p):
    return round(((p.get("impact",1)*.35)+(p.get("urgency",1)*.25)+(p.get("reach",1)*.20)+(p.get("feasibility",1)*.20))/5*100)

def finalize(d):
    ps=d.get("priorities",[])
    for p in ps:
        p["priority_score"]=score(p)
        # Normalize HCDP participant estimates conservatively.
        total=p.get("target_population_count")
        for row in p.get("hcdp_plan",[]):
            if total is not None and row.get("coverage_rate") is not None:
                est=round(total*float(row.get("coverage_rate") or 0))
                row["participant_estimate"]=est
                row["batch_estimate"]=math.ceil(est/30) if est else 0
            else:
                row["participant_estimate"]=None
                row["batch_estimate"]=None
                if row.get("coverage_rate",0)>0:
                    row["rationale"]=(row.get("rationale","")+" Jumlah pegawai target belum tersedia; peserta belum dapat dihitung secara valid.").strip()
    ps.sort(key=lambda x:x.get("priority_score",0),reverse=True)
    for i,p in enumerate(ps,1): p["rank"]=i
    return d

def ai_analyze(text,names):
    key=os.getenv("OPENAI_API_KEY")
    if not key: raise RuntimeError("OPENAI_API_KEY belum dikonfigurasi di server.")
    if len(text)>90000:
        text=text[:68000]+"\n[bagian tengah dipadatkan]\n"+text[-22000:]
    client=OpenAI(api_key=key)
    resp=client.responses.create(
      model=os.getenv("OPENAI_MODEL","gpt-5.6"),
      input=[{"role":"system","content":SYSTEM},
             {"role":"user","content":"SUMBER DOKUMEN: "+", ".join(names)+"\n\n"+text}])
    raw=resp.output_text.strip()
    if raw.startswith("```"): raw=raw.split("\n",1)[1].rsplit("```",1)[0]
    d=json.loads(raw)
    if len(d.get("priorities",[]))!=8: raise ValueError("AI tidak menghasilkan tepat 8 kompetensi.")
    return finalize(d)

@app.get("/")
def home(): return FileResponse(BASE/"static/index.html")

@app.get("/health")
def health(): return {"status":"ok","version":"5.0","service":"KOMPETENSI.AI"}

@app.post("/api/analyze")
async def analyze(files:List[UploadFile]=File(...)):
    if len(files)<1: raise HTTPException(400,"Unggah minimal satu dokumen.")
    parts=[];names=[]
    for f in files:
        if not f.filename.lower().endswith((".pdf",".docx")): raise HTTPException(400,f"Format {f.filename} tidak didukung.")
        data=await f.read()
        if len(data)>25*1024*1024: raise HTTPException(413,f"{f.filename} melebihi 25 MB.")
        try: t=extract(f.filename,data)
        except Exception as e: raise HTTPException(400,f"Gagal membaca {f.filename}: {e}")
        if not t.strip(): raise HTTPException(400,f"Tidak ada teks yang terbaca: {f.filename}")
        names.append(f.filename);parts.append(f"\n===== {f.filename} =====\n{t}")
    try: d=ai_analyze("\n".join(parts),names)
    except Exception as e: raise HTTPException(500,str(e))
    d["source_documents"]=names
    return JSONResponse(d)

@app.post("/api/export/csv")
async def export_csv(payload:dict):
    s=io.StringIO();w=csv.writer(s)
    w.writerow(["Rank","Kompetensi","Skor","Urgensi","Target Jabatan","Jumlah Target","2027 Peserta","2028 Peserta","2029 Peserta","2030 Peserta","2031 Peserta"])
    for p in payload.get("priorities",[]):
        roles="; ".join(x.get("role","") for x in p.get("target_roles",[]))
        years={x.get("year"):x.get("participant_estimate") for x in p.get("hcdp_plan",[])}
        w.writerow([p.get("rank"),p.get("competency"),p.get("priority_score"),p.get("urgency"),roles,p.get("target_population_count"),years.get(2027),years.get(2028),years.get(2029),years.get(2030),years.get(2031)])
    return StreamingResponse(iter([s.getvalue().encode("utf-8-sig")]),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=hcdp_5_tahun.csv"})

@app.post("/api/export/html")
async def export_html(payload:dict):
    e=lambda x:html.escape(str(x if x is not None else "-"))
    rows=""
    for p in payload.get("priorities",[]):
        roles="<br>".join(e(x.get("role")) for x in p.get("target_roles",[]))
        plan="".join(f"<td>{e(x.get('participant_estimate')) if x.get('participant_estimate') is not None else '—'}<br><small>{e(x.get('month'))}<br>{e(x.get('phase'))}</small></td>" for x in p.get("hcdp_plan",[]))
        rows+=f"<tr><td>{e(p.get('rank'))}</td><td><b>{e(p.get('competency'))}</b><br>{e(p.get('type'))}</td><td>{e(p.get('priority_score'))}</td><td>{roles}</td><td>{e(p.get('target_population_count'))}</td>{plan}</tr>"
    alerts="".join(f"<li><b>{e(a.get('severity'))}</b>: {e(a.get('issue'))} — {e(a.get('recommended_action'))}</li>" for a in payload.get("data_quality_alerts",[]))
    doc=f"""<!doctype html><html><head><meta charset='utf-8'><title>HCDP 5 Tahun</title><style>body{{font:13px Arial;color:#172235;margin:35px}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #ddd;padding:7px;vertical-align:top}}th{{background:#f3f6fa}}h1{{font-size:25px}}</style></head><body><h1>KOMPETENSI.AI — HCDP 5 Tahun</h1><p>{e(payload.get('executive_summary'))}</p><h2>Data Quality Alerts</h2><ul>{alerts}</ul><h2>Rencana 2027–2031</h2><table><tr><th>#</th><th>Kompetensi</th><th>Skor</th><th>Target Jabatan</th><th>Populasi</th><th>2027</th><th>2028</th><th>2029</th><th>2030</th><th>2031</th></tr>{rows}</table></body></html>"""
    return StreamingResponse(iter([doc.encode()]),media_type="text/html",headers={"Content-Disposition":"attachment; filename=hcdp_5_tahun.html"})

app.mount("/static",StaticFiles(directory=BASE/"static"),name="static")
