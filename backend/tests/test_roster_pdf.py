from datetime import date, timedelta
from io import BytesIO

import pytest
from reportlab.pdfgen import canvas

from parsers import parse_roster_zip


def _printed_roster(*, final_date=True, start=date(2026, 10, 18)):
    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(900, 180))
    pdf.setFont('Helvetica', 8)
    pdf.drawString(12, 157, 'Intercity Drivers Roster')
    pdf.drawString(12, 144, 'Layer: Top Fortnight ending 31/10/2026')
    widths = [12, 34] + [118 + 50 * i for i in range(15)] + [866]
    for x in widths:
        pdf.line(x, 47, x, 126)
    for y in (47, 107, 126):
        pdf.line(widths[0], y, widths[-1], y)
    pdf.drawString(14, 115, 'Line')
    pdf.drawString(38, 115, 'Crew')
    for i, x in enumerate(widths[2:-2]):
        if i != 13 or final_date:
            pdf.drawString(x + 2, 115, (start + timedelta(days=i)).strftime('%d/%m/%Y'))
    pdf.drawString(widths[-3] + 30, 114, 'O/T Shifts')

    pdf.drawString(14, 93, '1')
    active = 'Example, Alex'
    active_end = 38 + pdf.stringWidth(active, 'Helvetica', 8)
    pdf.drawString(38, 93, active)
    pdf.drawString(active_end, 93, 'Old')
    pdf.rect(active_end, 95.6, pdf.stringWidth('Old', 'Helvetica', 8), 0.36, fill=1, stroke=0)

    pdf.setFillColorRGB(0, 0, 1)
    pdf.drawString(170, 93, '11:16 - 20:50')
    pdf.rect(170, 92, 46, 0.48, fill=1, stroke=0)  # underline, not a strike
    pdf.drawString(220, 93, '06:00 - 14:00')
    pdf.rect(220, 95.6, 46, 0.36, fill=1, stroke=0)
    pdf.setFillColorRGB(0, 0, 0)
    pdf.drawString(170, 83, '3165 MQ')
    pdf.drawString(770, 93, '14:27 - 23:10')
    pdf.drawString(770, 83, '3658 MQ')
    pdf.drawString(824, 93, '21')
    pdf.save()
    return stream.getvalue()


def test_printed_roster_recovers_overlapped_date_and_ignores_struck_glyphs():
    parsed = parse_roster_zip(_printed_roster(), 'roster.pdf')
    assert parsed.warnings == []
    assert parsed.crew_names == {'1': 'Example, Alex'}
    days = parsed.lines['1']
    assert [(i, d.diag, d.r_start, d.r_end) for i, d in enumerate(days) if d.r_start] == [
        (1, '3165 MQ', '11:16', '20:50'),
        (13, '3658 MQ', '14:27', '23:10'),
    ]
    assert len(days) == 14
    assert days[2].diag == 'OFF'


@pytest.mark.parametrize('options', [{'final_date': False}, {'start': date(2026, 10, 19)}])
def test_printed_roster_rejects_unverified_dates_instead_of_guessing(options):
    with pytest.raises(ValueError, match='Could not verify 14 consecutive roster date columns'):
        parse_roster_zip(_printed_roster(**options), 'roster.pdf')
