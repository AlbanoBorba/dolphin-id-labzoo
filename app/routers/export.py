"""
DolphinID — Export router.

Handles CSV and HTML report exports for processing sessions (crop-based v3 schema).
"""
import csv
import html
import io
import json
import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlmodel import Session, select

from app.database import get_session
from app.models.result import Crop, ProcessingResult
from app.models.session import ProcessingSession

router = APIRouter(prefix="/api/export", tags=["Export"])


def _safe_filename_part(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    return cleaned.strip("_") or "session"


def _sanitize_csv_cell(value: str) -> str:
    """Prevent spreadsheet formula injection when exporting free-text notes/labels."""
    if value and value[0] in ("=", "+", "-", "@"):
        return f"'{value}"
    return value


def _fetch_session_rows(session_id: int, db: Session) -> list[tuple[ProcessingResult, list[Crop]]]:
    results = db.exec(
        select(ProcessingResult)
        .where(ProcessingResult.session_id == session_id)
        .order_by(ProcessingResult.original_filename, ProcessingResult.id)
    ).all()
    rows: list[tuple[ProcessingResult, list[Crop]]] = []
    for res in results:
        crops = db.exec(
            select(Crop)
            .where(Crop.result_id == res.id)
            .order_by(Crop.crop_index, Crop.id)
        ).all()
        rows.append((res, list(crops)))
    return rows


@router.get("/{session_id}/csv")
def export_csv(session_id: int, db: Session = Depends(get_session)):
    """Export session results as a CSV file (one row per crop, or one row for results without crops)."""
    session = db.get(ProcessingSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    rows = _fetch_session_rows(session_id, db)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "filename",
        "image_id",
        "encounter_id",
        "capture_date",
        "side",
        "result_status",
        "crop_index",
        "crop_status",
        "aspect_ratio",
        "yolo_confidence",
        "yolo_class",
        "predicted_id",
        "match_confidence",
        "confirmed_id",
        "rank_of_confirmed",
        "review_duration_ms",
        "reviewer_notes",
        "reviewed_at",
    ])

    for res, crops in rows:
        cap_iso = res.capture_date.isoformat() if res.capture_date else ""
        if not crops:
            writer.writerow([
                res.original_filename,
                res.image_id or "",
                res.encounter_id or "",
                cap_iso,
                res.side or "",
                res.status,
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                _sanitize_csv_cell(res.error_message or ""),
                "",
            ])
            continue

        for crop in crops:
            writer.writerow([
                res.original_filename,
                res.image_id or "",
                res.encounter_id or "",
                cap_iso,
                res.side or "",
                res.status,
                crop.crop_index,
                crop.status,
                f"{crop.aspect_ratio:.3f}" if crop.aspect_ratio is not None else "",
                f"{crop.yolo_confidence:.4f}" if crop.yolo_confidence is not None else "",
                crop.yolo_class or "",
                crop.predicted_id or "",
                f"{crop.match_confidence:.4f}" if crop.match_confidence is not None else "",
                crop.confirmed_id or "",
                crop.rank_of_confirmed if crop.rank_of_confirmed is not None else "",
                crop.review_duration_ms if crop.review_duration_ms is not None else "",
                _sanitize_csv_cell(crop.reviewer_notes or ""),
                crop.reviewed_at.isoformat() if crop.reviewed_at else "",
            ])

    output.seek(0)
    safe_name = _safe_filename_part(session.name)
    filename = f"dolphin_id_{safe_name}_{session.year}.csv"

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{session_id}/report", response_class=HTMLResponse)
def export_report(session_id: int, db: Session = Depends(get_session)):
    """Generate an HTML report for a processing session using the v3 crop-based schema."""
    session = db.get(ProcessingSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    rows = _fetch_session_rows(session_id, db)

    total_images = len(rows)
    needs_review = sum(1 for r, _ in rows if r.status == "needs_review")
    cataloged = sum(1 for r, _ in rows if r.status == "cataloged")
    no_detect = sum(1 for r, _ in rows if r.status == "no_detection")
    discarded = sum(1 for r, _ in rows if r.status == "discarded")
    failed = sum(1 for r, _ in rows if r.status == "failed")
    total_crops = sum(len(crops) for _, crops in rows)

    status_colors = {
        "cataloged": "#2A9D8F",
        "classified": "#2A9D8F",
        "approved": "#1D6FA5",
        "needs_review": "#D97706",
        "pending": "#D97706",
        "no_detection": "#6B6B6B",
        "discarded": "#8D99AE",
        "failed": "#E76F51",
    }

    table_rows: list[str] = []
    for res, crops in rows:
        safe_file = html.escape(res.original_filename)
        res_color = status_colors.get(res.status, "#333")
        if not crops:
            note = html.escape(res.error_message or "—")
            table_rows.append(
                f"<tr>"
                f"<td>{safe_file}</td>"
                f"<td style=\"color:{res_color};font-weight:600\">{html.escape(res.status)}</td>"
                f"<td>—</td>"
                f"<td>—</td>"
                f"<td>—</td>"
                f"<td>—</td>"
                f"<td style=\"font-size:0.85em;color:#555\">{note}</td>"
                f"</tr>"
            )
            continue

        for crop in crops:
            crop_color = status_colors.get(crop.status, "#333")
            final_id = html.escape(crop.confirmed_id or crop.predicted_id or "—")
            match_conf = f"{crop.match_confidence:.1%}" if crop.match_confidence is not None else "—"
            yolo_conf = f"{crop.yolo_confidence:.0%}" if crop.yolo_confidence is not None else "—"

            top5_str = "—"
            if crop.top5_matches:
                try:
                    matches = json.loads(crop.top5_matches)
                    if matches:
                        top5_str = " | ".join(
                            f"{html.escape(str(m.get('id', '?')))} ({float(m.get('score', 0.0)):.0%})"
                            for m in matches
                        )
                except (ValueError, TypeError):
                    top5_str = "—"

            table_rows.append(
                f"<tr>"
                f"<td>{safe_file} <span style=\"color:#777;font-size:0.8em\">(crop #{crop.crop_index})</span></td>"
                f"<td style=\"color:{crop_color};font-weight:600\">{html.escape(crop.status)}</td>"
                f"<td style=\"font-weight:700;font-size:1.05em\">{final_id}</td>"
                f"<td>{match_conf}</td>"
                f"<td>{yolo_conf}</td>"
                f"<td style=\"font-size:0.85em;color:#555\">{top5_str}</td>"
                f"<td style=\"font-size:0.85em;color:#555\">{html.escape(crop.reviewer_notes or '—')}</td>"
                f"</tr>"
            )

    safe_session_name = html.escape(session.name)
    generated_at = html.escape(str(session.completed_at or session.created_at))

    html_doc = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
    <meta charset="UTF-8">
    <title>DolphinID — Relatório: {safe_session_name}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{ font-family: 'Inter', system-ui, sans-serif; background: #F4F4F2; color: #2D3142; padding: 36px; }}
        h1 {{ color: #0A3D62; margin-bottom: 8px; }}
        .meta {{ color: #6B6B6B; margin-bottom: 24px; }}
        .stats {{ display: flex; flex-wrap: wrap; gap: 14px; margin-bottom: 28px; }}
        .stat {{ background: white; padding: 14px 20px; border-radius: 12px;
                 box-shadow: 0 2px 8px rgba(0,0,0,0.06); text-align: center; min-width: 110px; }}
        .stat .number {{ font-size: 1.8em; font-weight: 700; color: #0A3D62; }}
        .stat .label {{ font-size: 0.82em; color: #6B6B6B; }}
        table {{ width: 100%; border-collapse: collapse; background: white;
                 border-radius: 12px; overflow: hidden; box-shadow: 0 2px 8px rgba(0,0,0,0.06); }}
        th {{ background: #0A3D62; color: white; padding: 11px 14px; text-align: left; font-size: 0.9em; }}
        td {{ padding: 10px 14px; border-bottom: 1px solid #E5E7EB; font-size: 0.9em; }}
        tr:hover {{ background: #f8f9fa; }}
    </style>
</head>
<body>
    <h1>🐬 DolphinID — Relatório de Sessão</h1>
    <p class="meta">{safe_session_name} | Ano: {session.year} | Imagens: {total_images} | Crops: {total_crops} | Gerado em: {generated_at}</p>

    <div class="stats">
        <div class="stat"><div class="number">{total_images}</div><div class="label">Imagens</div></div>
        <div class="stat"><div class="number">{total_crops}</div><div class="label">Crops</div></div>
        <div class="stat"><div class="number">{needs_review}</div><div class="label">Revisão Pendente</div></div>
        <div class="stat"><div class="number">{cataloged}</div><div class="label">Catalogadas</div></div>
        <div class="stat"><div class="number">{no_detect}</div><div class="label">Sem Detecção</div></div>
        <div class="stat"><div class="number">{discarded}</div><div class="label">Descartadas</div></div>
        <div class="stat"><div class="number">{failed}</div><div class="label">Falharam</div></div>
    </div>

    <table>
        <thead>
            <tr>
                <th>Arquivo / Crop</th>
                <th>Status</th>
                <th>ID (Confirmado / Sugerido)</th>
                <th>Similaridade</th>
                <th>YOLO</th>
                <th>Top-K Sugestões</th>
                <th>Notas</th>
            </tr>
        </thead>
        <tbody>
            {''.join(table_rows)}
        </tbody>
    </table>
</body>
</html>"""

    return HTMLResponse(content=html_doc)
