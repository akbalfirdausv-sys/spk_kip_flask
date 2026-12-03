"""
Layanan Ekspor Laporan Hasil Seleksi ke Excel (.xlsx) dan PDF (.pdf)
menggunakan OpenPyXL dan ReportLab secara konsisten dengan data database.
"""

import io
from typing import List, Optional
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer


def generate_excel_report(hasil_list: List, judul: str = "Laporan Hasil Seleksi KIP Kuliah") -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Hasil Seleksi"

    ws.append([judul])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])

    headers = [
        "Peringkat", "NIM", "Nama Mahasiswa", "Fakultas", "Program Studi",
        "Penghasilan/Kapita (Rp)", "Tanggungan", "IPK", "Skor Prestasi",
        "Nilai Ekonomi (E)", "Skor Prioritas (S_P)", "Skor Akhir", "Kategori", "Status Penerimaan"
    ]
    ws.append(headers)
    header_fill = PatternFill(start_color="1D4ED8", end_color="1D4ED8", fill_type="solid")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=3, column=col_idx)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    for h in hasil_list:
        ws.append([
            h.peringkat if h.peringkat is not None else "-",
            h.nim_snapshot,
            h.nama_snapshot,
            h.fakultas_snapshot,
            h.prodi_snapshot,
            h.penghasilan_per_kapita_snapshot,
            h.jumlah_tanggungan_snapshot,
            h.ipk_snapshot,
            h.skor_prestasi,
            h.nilai_ekonomi,
            h.skor_prioritas,
            h.skor_akhir,
            h.kategori_prioritas,
            h.status_penerimaan,
        ])

    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 32)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def generate_pdf_report(hasil_list: List, judul: str = "Laporan Hasil Seleksi KIP Kuliah") -> io.BytesIO:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
    styles = getSampleStyleSheet()
    elements = [
        Paragraph(judul, styles["Title"]),
        Spacer(1, 10),
    ]

    data = [[
        "Rank", "NIM", "Nama", "Prodi", "C1 (Rp)", "C2", "IPK",
        "Prestasi", "E (Fuzzy)", "S_P", "Skor Akhir", "Status"
    ]]
    for h in hasil_list:
        data.append([
            str(h.peringkat) if h.peringkat is not None else "-",
            h.nim_snapshot,
            h.nama_snapshot[:22],
            h.prodi_snapshot[:18],
            f"{h.penghasilan_per_kapita_snapshot:,.0f}",
            str(h.jumlah_tanggungan_snapshot),
            f"{h.ipk_snapshot:.2f}",
            f"{h.skor_prestasi:.1f}",
            f"{h.nilai_ekonomi:.2f}",
            f"{h.skor_prioritas:.2f}",
            f"{h.skor_akhir:.2f}",
            h.status_penerimaan,
        ])

    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1d4ed8")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("ALIGN", (4, 1), (10, -1), "RIGHT"),
    ]))
    elements.append(table)
    doc.build(elements)
    buf.seek(0)
    return buf
