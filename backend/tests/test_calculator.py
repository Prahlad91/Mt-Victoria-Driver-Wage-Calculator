"""Unit tests for the EA 2025 calculation engine.
Every test maps to a PRD section and EA clause.
Run from backend/: pytest tests/ -v
"""
import pytest
from models import RateConfig, PayrollCodes, DayState, CalculateRequest
from calculator import compute_day, compute_fortnight, get_km_credit, round_hrs_ea
from helpers import make_day

B = 49.81842  # EA 2025 base rate (Sch. 4A)


# ─── Helpers ─────────────────────────────────────────────────────────────────

def r2(n: float) -> float:
    return round(n, 2)


def names(day_result) -> list:
    return [c.name for c in day_result.components]


def amount_by_keyword(day_result, keyword: str) -> float:
    return r2(sum(c.amount for c in day_result.components if keyword.lower() in c.name.lower()))


def _make_fn_request(days, payslip_total=None, is_short_fortnight=None):
    return CalculateRequest(
        fortnight_start="2025-08-10",
        roster_line=1,
        public_holidays=[],
        payslip_total=payslip_total,
        config=RateConfig(),
        codes=PayrollCodes(),
        days=days,
        unassoc_amt=0.0,
        is_short_fortnight=is_short_fortnight,
    )


# ─── EA Cl. 134.3(b) rounding ────────────────────────────────────────────── PRD §5.4

class TestEARounding:
    def test_under_30_min_disregarded(self):
        assert round_hrs_ea(8.4) == 8

    def test_exactly_30_min_rounds_up(self):
        assert round_hrs_ea(8.5) == 9

    def test_59_min_rounds_up(self):
        assert round_hrs_ea(7.983) == 8

    def test_whole_number_unchanged(self):
        assert round_hrs_ea(8.0) == 8


@pytest.mark.parametrize("dow, cm, next_ph, expected", [
    (5, True, False, False),   # Friday to Saturday
    (5, False, False, False),  # Same shift, overnight inferred from the actual times
    (0, True, False, True),    # Sunday to Monday
    (0, True, True, False),    # Sunday to a Monday public holiday
    (4, True, False, True),    # Thursday to Friday
])
def test_overnight_special_loading_uses_sign_off_date(cfg, codes, dow, cm, next_ph, expected):
    day = make_day(a_start="18:00", a_end="02:00", dow=dow, cm=cm)
    result = compute_day(day, cfg, codes, next_ph=next_ph, next_dow=(dow + 1) % 7)
    assert [c.amount for c in result.components if c.code == "1470"] == (
        [r2(cfg.add_loading)] if expected else []
    )


@pytest.mark.parametrize("dow, next_ph, expected_hours", [(1, False, ["2.00 hrs"]), (5, False, []), (1, True, [])])
def test_overnight_night_penalty_uses_actual_hours(cfg, codes, dow, next_ph, expected_hours):
    day = make_day(r_start="16:16", r_end="00:16", a_start="18:00", a_end="02:00", dow=dow, cm=True)
    result = compute_day(day, cfg, codes, next_ph=next_ph, next_dow=dow + 1)
    assert [c.hrs for c in result.components if c.code == "1487" and "(next day)" in c.name] == expected_hours
    assert result.hours == 9.73
    if expected_hours:
        assert [c.hrs for c in result.components if c.code == "1026"] == ["1.73 hrs"]


# ─── KM credit table (Cl. 146.4) ─────────────────────────────────────────── PRD §5.5

class TestKmCredit:
    def test_below_161_returns_none(self):
        assert get_km_credit(160) is None
        assert get_km_credit(0) is None

    def test_161_band(self):
        assert get_km_credit(161) == 5.0
        assert get_km_credit(192) == 5.0

    def test_225_band(self):
        # v3.12: corrected to 8.0h (was 7.0h — depot chart evidence)
        assert get_km_credit(225) == 8.0
        assert get_km_credit(256) == 8.0

    def test_257_band(self):
        assert get_km_credit(257) == 8.0
        assert get_km_credit(289) == 8.0

    def test_290_band(self):
        assert get_km_credit(290) == 9.0

    def test_644_extension(self):
        assert get_km_credit(660) == 20.0   # 644+16 = +0.5 → 20.0
        assert get_km_credit(676) == 20.5   # 644+32 = +1.0 → 20.5


# ─── Ordinary weekday ────────────────────────────────────────────────────── PRD §5.1

class TestOrdinaryWeekday:
    def test_exactly_8hrs_no_ot(self, cfg, codes):
        day = make_day(a_start="06:00", a_end="14:00", dow=1)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == r2(8 * B)
        assert result.hours == 8.0
        assert not any("OT" in n for n in names(result))

    def test_off_day_returns_zero(self, cfg, codes):
        day = make_day(diag="OFF", a_start="", a_end="", dow=1)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == 0.0
        assert result.hours == 0.0


# ─── Overtime (Cl. 78.3) ─────────────────────────────────────────────────── PRD §5.2
#
# Cl. 78.3 (Page 93 of the EA 2025): "Overtime worked in excess of 8 hours in any
# one Shift will be paid at the rate of time and one half for the first 3 hours
# and double time thereafter."

class TestOvertime:
    def test_exactly_2hrs_ot_tier1(self, cfg, codes):
        """10 hrs: 8 ordinary + 2 OT at 1.5×. Code 1026."""
        day = make_day(a_start="06:00", a_end="16:00", dow=1)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == r2(r2(8 * B) + r2(2 * B * 1.5))
        assert any(c.code == "1026" for c in result.components)
        assert not any(c.code == "1110" for c in result.components)

    def test_3hrs_ot_all_at_tier1(self, cfg, codes):
        """11 hrs: 8 ordinary + 3 OT all at 1.5× (still within the 3-hr tier-1 band).
        Was incorrectly 2+1 split in v3.18 and earlier (fixed v3.19 per Cl. 78.3).
        11h > 10h so also picks up the Cl. 143.5 flat $14.55 (code 1496)."""
        day = make_day(a_start="06:00", a_end="17:00", dow=1)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == r2(r2(8 * B) + r2(3 * B * 1.5) + cfg.exp_over_10h_rate)
        assert any(c.code == "1026" for c in result.components)
        assert any(c.code == "1496" for c in result.components)
        assert not any(c.code == "1110" for c in result.components)

    def test_4hrs_ot_splits_at_3(self, cfg, codes):
        """12 hrs: 8 ordinary + 3 OT tier1 (1.5×) + 1 OT tier2 (2.0×). Code 1110 emitted.
        Locks in the Cl. 78.3 3-hr boundary so a future regression cannot move it.
        12h > 10h so also picks up the Cl. 143.5 flat $14.55 (code 1496)."""
        day = make_day(a_start="06:00", a_end="18:00", dow=1)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == r2(r2(8 * B) + r2(3 * B * 1.5) + r2(1 * B * 2.0) + cfg.exp_over_10h_rate)
        assert any(c.code == "1026" for c in result.components)
        assert any(c.code == "1110" for c in result.components)
        assert any(c.code == "1496" for c in result.components)


# ─── Shift penalties (Sch. 4B / Cl. 134.3) ──────────────────────────────── PRD §5.4

class TestShiftPenalties:
    def test_night_shift_penalty_applied(self, cfg, codes):
        """Sign-on 22:00 (night) — Item 7 (code 1487) applied."""
        day = make_day(a_start="22:00", a_end="06:00", cm=True, dow=1)
        result = compute_day(day, cfg, codes)
        assert any(c.code == "1487" for c in result.components)
        pen = amount_by_keyword(result, "Night")
        assert pen == r2(8 * 5.69)

    def test_early_morning_penalty_applied(self, cfg, codes):
        """Sign-on 04:30 (early morning) — Item 8 (code 1483) applied."""
        day = make_day(a_start="04:30", a_end="12:30", dow=2)
        result = compute_day(day, cfg, codes)
        assert any(c.code == "1483" for c in result.components)
        pen = amount_by_keyword(result, "Morning")
        assert pen == r2(8 * 4.84)

    def test_afternoon_penalty_not_triggered_before_1800(self, cfg, codes):
        """Sign-on 09:00: ordinary ends 17:00 < 18:00 → NO afternoon penalty (v3.11 fix)."""
        day = make_day(a_start="09:00", a_end="18:30", dow=1)
        result = compute_day(day, cfg, codes)
        assert not any("Afternoon" in n for n in names(result))

    def test_afternoon_penalty_triggered_after_1800(self, cfg, codes):
        """Sign-on 14:00: ordinary ends 22:00 > 18:00 → afternoon penalty applies."""
        day = make_day(a_start="14:00", a_end="22:30", dow=3)
        result = compute_day(day, cfg, codes)
        assert any("Afternoon" in n for n in names(result))

    def test_no_penalty_on_saturday(self, cfg, codes):
        """Shift penalties NOT payable on Saturday (Cl. 134.3(a))."""
        day = make_day(a_start="22:00", a_end="06:00", cm=True, dow=6)
        result = compute_day(day, cfg, codes)
        assert not any(c.code in ("1487", "1483") for c in result.components)

    def test_no_penalty_on_sunday(self, cfg, codes):
        day = make_day(a_start="04:00", a_end="12:00", dow=0)
        result = compute_day(day, cfg, codes)
        assert not any(c.code in ("1487", "1483") for c in result.components)

    def test_no_penalty_on_ph(self, cfg, codes):
        day = make_day(a_start="22:00", a_end="06:00", cm=True, dow=1, ph=True)
        result = compute_day(day, cfg, codes)
        assert not any(c.code in ("1487", "1483") for c in result.components)

    def test_ea_rounding_under_30min(self, cfg, codes):
        """7h 20min night shift: 20 min fraction < 30 → 7 hrs penalty billed, not 8."""
        day = make_day(a_start="22:00", a_end="05:20", r_start="22:00", r_end="05:20", cm=True, dow=1)
        result = compute_day(day, cfg, codes)
        pen = amount_by_keyword(result, "Night")
        assert pen == r2(7 * 5.69)


# ─── Weekend rates ───────────────────────────────────────────────────────── PRD §5.1

class TestWeekendRates:
    def test_saturday_ordinary(self, cfg, codes):
        day = make_day(a_start="06:00", a_end="14:00", dow=6)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == r2(8 * B * 1.5)

    def test_sunday_ordinary(self, cfg, codes):
        day = make_day(a_start="06:00", a_end="14:00", dow=0)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == r2(r2(8 * B) + r2(8 * B))

    def test_saturday_ot_double_time(self, cfg, codes):
        """Saturday OT >8 hrs is double time (Sch. 4A)."""
        day = make_day(a_start="06:00", a_end="15:00", dow=6)  # 9 hrs
        result = compute_day(day, cfg, codes)
        assert result.total_pay == r2(8 * B * 1.5 + 1 * B * 2.0)


# ─── Public holiday (Cl. 31) ─────────────────────────────────────────────── PRD §5.3

class TestPublicHoliday:
    def test_ph_weekday_rate(self, cfg, codes):
        # 1011 (8h base) + 1063 (8h × 50%) + 1010 (8h accrued day) = 8B × 2.5
        day = make_day(a_start="06:00", a_end="14:00", dow=1, ph=True)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == r2(8 * B * 2.5)

    def test_ph_weekend_rate(self, cfg, codes):
        # 1011 (8h base) + 1063 (8h × 150%) + 1010 (8h accrued day) = 8B × 3.5
        day = make_day(a_start="06:00", a_end="14:00", dow=6, ph=True)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == r2(8 * B * 3.5)

    def test_ph_weekday_ot_flat_200(self, cfg, codes):
        """10h weekday PH: OT is flat 200% (code 1027), not Cl. 78.3 tiered.
        Verified against real payslip (25 Dec 2025 / 26 Dec 2025).
        Total = 1010(8B) + 1011(8B) + 1027(2B×2) + 1063(8B×0.5)"""
        day = make_day(a_start="06:00", a_end="16:00", dow=1, ph=True)
        result = compute_day(day, cfg, codes)
        ot_comp = next(c for c in result.components if c.code == '1027')
        assert ot_comp.amount == r2(2 * B * 2.0)  # flat 200%, not stacked
        assert result.total_pay == r2(8*B + 8*B + 2*B*2.0 + 8*B*0.5)


# ─── KM credit pay (Cl. 146.4) ──────────────────────────────────────────── PRD §5.5

class TestKmCreditPay:
    @pytest.mark.parametrize("actual_km, distance, build_mins, finish, expected", [
        (312.231, 312.231, 1, "14:00", 0.5),
        (312.230, 312.231, 1, "14:00", 0),
        (None, 312.231, 1, "14:00", 0),
        (312.231, None, 1, "14:00", 0),
        (312.231, 312.231, 0, "14:00", 0),
        (312.231, 312.231, 1, "14:30", 0),
        (312.231, 312.231, 1, "14:31", 0),
    ])
    def test_chart_build_up(self, cfg, codes, actual_km, distance, build_mins, finish, expected):
        day = make_day(a_start="06:00", a_end=finish, km=400, dow=0,
                       claim_liftup_layback=False, r_hrs=9).model_copy(update={
            "diag_num": "3158", "actual_km": actual_km, "assoc_distance_km": distance,
            "assoc_build_up_mins": build_mins, "assoc_calc_mins": 510,
        })
        result = compute_day(day, cfg, codes)
        assert amount_by_keyword(result, "Assoc Wrk Time") == r2(expected * B)

    def test_below_161km_no_credit(self, cfg, codes):
        day = make_day(a_start="06:00", a_end="14:00", km=150.0, dow=1)
        result = compute_day(day, cfg, codes)
        assert amount_by_keyword(result, "Assoc Wrk Time") == 0.0

    def test_wobod_build_up_uses_actual_overnight_duration(self):
        day = make_day(a_start="15:32", a_end="00:43", cm=True, wobod=True, r_hrs=8).model_copy(update={
            "diag_num": "3662", "actual_km": 312.231, "assoc_distance_km": 312.231,
            "assoc_build_up_mins": 1, "assoc_calc_mins": 550,
        })
        result = compute_fortnight(_make_fn_request([day]))
        assert not any(c.code == "1454" for c in result.days[0].components)


# ─── WOBOD (Cl. 140.4 + Cl. 140.7) ─────────────────────────────────────── PRD §5.6

class TestWobod:
    """WOBOD is computed at fortnight level (compute_fortnight pass 2), not per-day.
    compute_day emits a $0 WOBOD_PENDING sentinel; components are filled by the
    fortnight calculation with the weekday OT-shift counter applied."""

    def _wobod_result(self, dow, n_wobod=1):
        """Build a minimal fortnight with n_wobod WOBOD shifts."""
        days = [make_day(diag="OFF", a_start="", a_end="", dow=0)] * (14 - n_wobod)
        for _ in range(n_wobod):
            days.append(make_day(a_start="06:00", a_end="14:00", wobod=True, dow=dow))
        return compute_fortnight(_make_fn_request(days))

    def test_weekday_wobod_1_primary_150pct(self):
        """1st weekday WOBOD: Cl. 140.4(a) 150% (code 1100) + Cl. 140.7 50% loading (code 1059)."""
        result = self._wobod_result(dow=1)
        wobod_comps = [c for dr in result.days for c in dr.components]
        primary = next((c for c in wobod_comps if c.code == "1100"), None)
        loading = next((c for c in wobod_comps if c.code == "1059"), None)
        assert primary is not None, "Code 1100 (150% primary) not found"
        assert loading is not None, "Code 1059 (50% loading) not found"
        assert primary.amount == r2(8 * B * 1.5)
        assert loading.amount == r2(8 * B * 0.5)

    def test_sunday_wobod_250pct(self):
        """Sunday WOBOD: Cl. 140.4(d) 250% (code 1110) + 50% loading."""
        result = self._wobod_result(dow=0)
        wobod_comps = [c for dr in result.days for c in dr.components]
        primary = next((c for c in wobod_comps if c.code == "1110"), None)
        loading = next((c for c in wobod_comps if c.code == "1059"), None)
        assert primary is not None, "Code 1110 (250% primary) not found"
        assert loading is not None, "Code 1059 (50% loading) not found"
        assert primary.amount == r2(8 * B * 2.5)
        assert loading.amount == r2(8 * B * 0.5)

    def test_wobod_sunday_into_monday_public_holiday(self):
        sunday = make_day(a_start="15:32", a_end="00:43", wobod=True, cm=True, dow=0)
        sunday.date = "2025-08-10"
        monday = make_day(diag="PHNW", a_start="", a_end="", ph=False)
        tuesday = make_day(wobod=True, dow=2)
        wednesday = make_day(wobod=True, dow=3)
        request = _make_fn_request([sunday, monday, tuesday, wednesday])
        request.public_holidays = ["2025-08-11"]
        result = compute_fortnight(request)
        rows = [c for c in result.days[0].components if "post-midnight" in c.name]
        assert [(c.code, c.hrs, c.amount) for c in rows] == [
            ("1110", "0.72 hrs", r2(0.72 * B * 2.5)),
            ("1059", "0.72 hrs", r2(0.72 * B * 0.5)),
        ]
        assert any(c.code == "1100" for c in result.days[2].components)
        assert any(c.code == "1100" for c in result.days[3].components)

    def test_weekday_wobod_counter_3rd_uses_200pct(self):
        """3rd weekday WOBOD upgrades to 200% primary (Cl. 140.4(b), code 1110)."""
        days = [make_day(diag="OFF", a_start="", a_end="", dow=0)] * 11
        for d in [1, 2, 3]:  # Mon, Tue, Wed — 3 weekday WOBODs
            days.append(make_day(a_start="06:00", a_end="14:00", wobod=True, dow=d))
        result = compute_fortnight(_make_fn_request(days))
        wobod_days = [dr for dr in result.days if dr.hours > 0]
        third = wobod_days[2]
        codes_found = {c.code for c in third.components}
        assert "1110" in codes_found, "3rd weekday WOBOD should use 200% (code 1110)"
        assert "1100" not in codes_found, "3rd weekday WOBOD must NOT use 150% (code 1100)"

    def test_no_4hr_minimum(self):
        """No 4-hr minimum on WOBOD — paid on actual hours only (v3.11 fix)."""
        # 3 hr WOBOD shift — should be paid exactly 3 hrs
        days = [make_day(diag="OFF", a_start="", a_end="", dow=0)] * 13
        days.append(make_day(a_start="06:00", a_end="09:00", wobod=True, dow=1))
        result = compute_fortnight(_make_fn_request(days))
        wobod_day = next(dr for dr in result.days if dr.hours > 0)
        assert wobod_day.hours == 3.0, f"Expected 3h, got {wobod_day.hours}"
        primary = next(c for c in wobod_day.components if c.code == "1100")
        assert primary.amount == r2(3 * B * 1.5)


# ─── ADO pay (Cl. 120) ──────────────────────────────────────────────────── PRD §5.8

class TestAdoPay:
    """ADO per-day returns $0; the ±4h Adjustment (code 1462) is at fortnight level."""

    def test_ado_day_returns_zero_pay(self, cfg, codes):
        day = make_day(diag="ADO", a_start="", a_end="", dow=3, is_short=True)
        result = compute_day(day, cfg, codes)
        assert result.total_pay == 0.0

    def test_ado_fortnight_adjustment_short(self):
        """Short fortnight: +4h adjustment (code 1462, positive amount)."""
        days = [make_day(diag="ADO", a_start="", a_end="", dow=1)] + \
               [make_day(diag="OFF", a_start="", a_end="", dow=0)] * 13
        result = compute_fortnight(_make_fn_request(days))
        assert result.fortnight_type == "short"
        ado = next((c for c in result.fortnight_components if c.code == "1462"), None)
        assert ado is not None, "1462 ADO Adjustment not found"
        assert ado.amount == r2(4.0 * B)
        assert result.ado_payout == r2(4.0 * B)

    def test_ado_fortnight_adjustment_long(self):
        """Long fortnight (no ADO days): negative 4h adjustment."""
        days = [make_day(diag="OFF", a_start="", a_end="", dow=0)] * 14
        result = compute_fortnight(_make_fn_request(days))
        assert result.fortnight_type == "long"
        ado = next((c for c in result.fortnight_components if c.code == "1462"), None)
        assert ado is not None
        assert ado.amount == r2(-4.0 * B)
        assert result.ado_payout == 0.0

    def test_was_ado_preserves_short_fortnight(self):
        """was_ado=True on a WOBOD day still makes the fortnight 'short' (v3.11 fix)."""
        # Day was rostered ADO but driver worked it as WOBOD
        days = [make_day(diag="OFF", a_start="", a_end="", dow=0)] * 13
        wobod_day = DayState(
            date="2025-08-11", dow=1, diag="WOBOD",
            a_start="09:00", a_end="17:00", wobod=True, was_ado=True,
        )
        days.append(wobod_day)
        result = compute_fortnight(_make_fn_request(days))
        assert result.fortnight_type == "short", "was_ado should keep fortnight type short"


# ─── Lift-up / Layback (Cl. 131) ────────────────────────────────────────── PRD §5.7

class TestLiftupLayback:
    """v3.11: lift-up/layback are informational flags only.
    Pay is calculated from the effective window as a single total — no separate components."""

    def test_liftup_expands_effective_window(self, cfg, codes):
        """claim=Yes, started 30 min early: effective 7.5h window, all ordinary."""
        day = make_day(
            a_start="06:00", a_end="13:30",
            r_start="06:30", r_end="13:30",
            dow=1,
        )
        result = compute_day(day, cfg, codes)
        assert result.hours == 7.5
        assert result.total_pay == r2(7.5 * B)
        assert any("Lift-up" in f or "lift" in f.lower() for f in result.flags)

    def test_layback_extends_into_ot(self, cfg, codes):
        """claim=Yes, 2h layback: 10h effective window = 8h ordinary + 2h OT."""
        day = make_day(
            a_start="06:00", a_end="16:00",
            r_start="06:00", r_end="14:00",
            dow=1,
        )
        result = compute_day(day, cfg, codes)
        assert result.hours == 10.0
        assert result.total_pay == r2(r2(8 * B) + r2(2 * B * 1.5))

    def test_claim_no_uses_actual_only(self, cfg, codes):
        """claim=No: paid on actual times only, no scheduled-hours guarantee."""
        day = make_day(
            a_start="06:00", a_end="13:30",
            r_start="06:30", r_end="14:30",  # scheduled is 8h, actual is 7.5h
            dow=1,
            claim_liftup_layback=False,
        )
        result = compute_day(day, cfg, codes)
        assert result.hours == 7.5  # actual only, no guarantee

    def test_claim_toggle_is_sole_control(self, cfg, codes):
        """Toggle=True always claims lift-up/layback; Toggle=False always uses actual times.
        Auto-suppress removed in v3.51 — the toggle is the only control."""
        base_kwargs = dict(
            date="2025-08-11", dow=6, diag="3652",
            r_start="04:43", r_end="12:58",
            a_start="12:00", a_end="20:00",
        )
        # claim=True → effective window 04:43-20:00 = 15.28h (lift-up claimed)
        claimed = compute_day(DayState(**base_kwargs, claim_liftup_layback=True), cfg, codes)
        assert claimed.hours > 8.0
        assert any("lift-up" in f.lower() or "layback" in f.lower() for f in claimed.flags)
        # claim=False → actual times only = 8.00h
        not_claimed = compute_day(DayState(**base_kwargs, claim_liftup_layback=False), cfg, codes)
        assert not_claimed.hours == 8.0


# ─── Full fortnight ──────────────────────────────────────────────────────── PRD §FR-03

class TestComputeFortnight:
    def test_short_fortnight_detected_from_ado(self):
        days = [make_day(diag="OFF", a_start="", a_end="", dow=0)] * 13
        days.append(make_day(diag="ADO", a_start="", a_end="", dow=5, is_short=True))
        assert compute_fortnight(_make_fn_request(days)).fortnight_type == "short"

    def test_long_fortnight_no_ado(self):
        days = [make_day(diag="OFF", a_start="", a_end="", dow=0)] * 14
        assert compute_fortnight(_make_fn_request(days)).fortnight_type == "long"

    def test_payslip_variance_flagged(self):
        days = [make_day(a_start="06:00", a_end="14:00", dow=1)] * 10
        days += [make_day(diag="OFF", a_start="", a_end="", dow=0)] * 4
        result = compute_fortnight(_make_fn_request(days, payslip_total=1.00))
        assert result.audit.payslip_variance is not None
        assert abs(result.audit.payslip_variance) > 0.10
        assert any("variance" in f.lower() for f in result.audit.flags)

    def test_pooled_ordinary_1001_sums_correctly(self):
        """Fortnight-level 1001 pools per-day ordinary amounts (sum-of-rounded)."""
        days = [make_day(a_start="06:00", a_end="14:00", dow=1)] * 5
        days += [make_day(diag="OFF", a_start="", a_end="", dow=0)] * 9
        result = compute_fortnight(_make_fn_request(days))
        pooled = next(
            (c for c in result.fortnight_components if c.code == "1001" and c.date is None),
            None,
        )
        assert pooled is not None, "Pooled 1001 component not found"
        assert pooled.amount == 5 * r2(8.0 * B)


# ─── PH worked — paid vs accrued (Cl. 31.5) ──────────────────────────────── PRD §5.3, §5.9

class TestPublicHolidayWorked:
    def test_phw_pays_loading_plus_additional_day(self, cfg, codes):
        """`PHW` — Cl. 31.5: pay 150% loading on rostered hours + 8-hr additional day."""
        day = make_day(a_start="06:00", a_end="14:00", dow=1, ph=True, leave_cat="PHW")
        result = compute_day(day, cfg, codes)
        expected = r2(r2(8 * B * 1.5) + r2(8 * B))
        # _compute_leave uses single rounding on (loading + add_day); accept either form
        assert abs(result.total_pay - expected) < 0.01
        loading_components = [c for c in result.components if "loading" in c.name.lower()]
        add_day_components = [c for c in result.components if "additional day" in c.name.lower()]
        assert len(loading_components) == 1
        assert len(add_day_components) == 1
        assert any("additional day" in f.lower() or "31.5" in f for f in result.flags)

    def test_phwa_pays_loading_only_no_additional_day(self, cfg, codes):
        """`PHWA` (new v3.20) — Cl. 31.5(a)+(b): pay 150% loading ONLY; additional 8-hr
        day accrues for future off-day rather than being paid this fortnight."""
        day = make_day(a_start="06:00", a_end="14:00", dow=1, ph=True, leave_cat="PHWA")
        result = compute_day(day, cfg, codes)
        # Only the 150% loading is paid: 8 hrs × base × 1.5
        expected = r2(8 * B * 1.5)
        assert result.total_pay == expected
        # Exactly one component, the loading line
        assert len(result.components) == 1
        assert "loading" in result.components[0].name.lower()
        # No "additional day" line item
        assert not any("additional day" in c.name.lower() for c in result.components)
        # Flag must mention the accrual
        assert any("accru" in f.lower() for f in result.flags)
