import io

import openpyxl

from parsers import _parse_chart_text, parse_assoc_chart_file


def test_csv_keeps_decimal_distance_when_column_order_changes():
    content = b"Diagram,Distance (km),Assoc Calc mins,Build Up mins\n3662,312.231,550,1\n"
    chart = parse_assoc_chart_file(content, "chart.csv").chart
    assert chart["3662"]["distanceKm"] == 312.231
    assert chart["3662"]["assocCalcMins"] == 550


def test_excel_distinguishes_distance_from_distance_pay_time():
    book = openpyxl.Workbook()
    book.active.append(["Diagram", "Dist Pay (km)", "Distance (km)", "Assoc Calc", "Build Up"])
    book.active.append([3662, "9:00", 312.231, "9:00", "0:01"])
    content = io.BytesIO()
    book.save(content)
    chart = parse_assoc_chart_file(content.getvalue(), "chart.xlsx").chart
    assert chart["3662"]["distanceKm"] == 312.231
    assert chart["3662"]["buildUpMins"] == 1


def test_extracted_text_keeps_ocr_distance():
    chart, _ = _parse_chart_text("3662 .S..... 8:59 312.231 - - 9:00 9:00 +0:01")
    assert chart["3662"]["distanceKm"] == 312.231
    assert chart["3662"]["buildUpMins"] == 1


def test_browser_ocr_upload_keeps_original_filename_and_payment_fields(monkeypatch):
    def unexpected_server_ocr(_):
        raise AssertionError("Browser OCR must not invoke server OCR")

    monkeypatch.setattr("parsers._ocr_image", unexpected_server_ocr)
    parsed = parse_assoc_chart_file(
        b"3662 .S..... 8:59 312.231 - - 9:00 9:00 +0:01", "chart.jpeg", browser_ocr=True,
    )
    assert parsed.source_file == "chart.jpeg"
    assert parsed.chart["3662"] == {
        "distanceKm": 312.231, "unAssocMins": 0, "assocPaymentMins": 0,
        "assocCalcMins": 540, "buildUpMins": 1,
    }


def test_browser_ocr_rebuilds_skewed_rows_and_does_not_infer_missing_build_up():
    lines = ["level\tleft\ttop\twidth\theight\ttext"]
    for y, row in [
        (100, ("3660", "7:39", "283.928", "3:37", "", "8:00", "11:37", "+3:58")),
        (130, ("3661", "8:58", "312.231", "", "", "9:00", "9:00", "")),
        (160, ("3662", "8:59", "312.231", "", "", "9:00", "9:00", "+0;")),
    ]:
        for col, word in reversed(list(zip((0, 2, 3, 4, 5, 6, 7, 8), row))):
            if word:
                lines.append(f"5\t{100 + col * 100}\t{y - col * 3}\t30\t14\t{word}")
    lines.append("5\t925\t136\t20\t14\t01")
    parsed = parse_assoc_chart_file("\n".join(lines).encode(), "chart.jpeg", browser_ocr=True)
    assert parsed.chart == {
        "3660": {"distanceKm": 283.928, "unAssocMins": 217, "assocPaymentMins": 0,
                 "assocCalcMins": 697, "buildUpMins": 238},
        "3662": {"distanceKm": 312.231, "unAssocMins": 0, "assocPaymentMins": 0,
                 "assocCalcMins": 540, "buildUpMins": 1},
    }
    assert any("Diagram 3661" in warning for warning in parsed.warnings)


def test_extracted_text_does_not_turn_negative_build_up_into_positive():
    chart, _ = _parse_chart_text("3662 .S..... 9:01 312.231 - - 9:00 9:00 -0:01")
    assert chart["3662"]["buildUpMins"] <= 0
