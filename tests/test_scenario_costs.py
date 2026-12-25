"""Senaryo maliyeti: elle hesaplanan sayılar, eksik girdiler, ek yatırımın karşılığı, gerçek simülasyonla bağımsız doğrulama.

Elle kurulan deney (3 tekrar, 8 saatlik pencere, forklift yolu 0,20 TRY/m, katkı payı 200, operatör 250 TRY/saat):

    tekrar                      1      2      3    ortalama
    mevcut verim              6,0    7,0    8,0    7
    mevcut yol (m)            800    880    960         -> 20, 22, 24 TRY/saat
    +1 operatör verimi        8,0    9,1    9,9         -> +2,0 +2,1 +1,9
    +1 operatör yolu (m)     1200   1280   1120         -> 30, 32, 28 TRY/saat -> 10, 10, 4 fazla
    net                       140    160    126    142
"""
from __future__ import annotations

import random
import re

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from scipy.stats import ttest_rel

from backend import services
from backend.analytics.number_format import money
from backend.analytics.scenario_costs import (
    NEEDS_RERUN,
    cost_columns,
    cost_fields,
    cost_rows,
    read_cost,
    scenario_costs,
    with_costs,
)
from backend.database import configure_database
from backend.demo.demo_factory import build_demo_project
from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import (
    CostConfig,
    LayoutChange,
    ResourceScenario,
    ScenarioExperiment,
    ScenarioExperimentConfig,
    ScenarioOutcome,
    VehicleType,
)
from backend.simulation.engine import run_simulation
from backend.simulation.experiments import paired_deltas, run_scenario_experiment

OP, FK = VehicleType.OPERATOR, VehicleType.FORKLIFT
ROAD = {FK: 0.20}
FULL = CostConfig(cost_per_meter=ROAD, labor_cost_per_hour=250, vehicle_cost_per_hour={FK: 600}, machine_price={"drill": 1_000_000},
                  relocation_cost_per_station=10_000, relocation_downtime_h=10, margin_per_unit=200, assumed=False)
BASE = ([6.0, 7.0, 8.0], [800, 880, 960])
ONE_OP = ([8.0, 9.1, 9.9], [1200, 1280, 1120])
# ad: (operatör, forklift, makine, yerleşim, verim, yol)
CASES = {
    "op": (1, 0, 0, False, *ONE_OP),
    "makine": (0, 0, 1, False, [6.0, 7.1, 7.9], BASE[1]),
    "yerlesim": (0, 0, 0, True, [6.5, 7.6, 8.4], [400, 480, 400]),
    "op+makine": (1, 0, 1, False, [8.2, 9.4, 10.3], ONE_OP[1]),
    "forklift": (0, 1, 0, False, [6.0, 7.0, 8.0], BASE[1]),
}


@pytest.fixture(scope="module")
def demo():
    p = build_demo_project()
    return p, compute_routes(p.layout, derive_flow_edges(p))


@pytest.fixture(scope="module")
def build(demo):
    """Verimi ve forklift yolunu tekrar tekrar elle verilen deney kurar (geri kalan alanlar gerçek bir koşudan gelir)."""
    p, routes = demo
    real = run_simulation(p, routes, p.sim_config.model_copy(update={"replications": 3}), record_events=False)

    def sim(thr, metres):
        kp = [k.model_copy(update={"throughput_per_hour": t}) for k, t in zip(real.replication_kpis, thr, strict=True)]
        res = [[r.model_copy(update={"distance_m": m * 0.75, "empty_travel_m": m * 0.25} if r.vehicle == FK else
                             {"distance_m": 0.0, "empty_travel_m": 0.0}) for r in rep]
               for rep, m in zip(real.replication_resources, metres, strict=True)]
        return real.model_copy(update={"replication_kpis": kp, "replication_resources": res,
                                       "kpis": real.kpis.model_copy(update={"throughput_per_hour": sum(thr) / 3})})

    base = sim(*BASE)

    def make(*names, cases=CASES) -> ScenarioExperiment:
        out = []
        for n in names:
            op, fk, machine, lay, thr, metres = cases[n]
            s = ResourceScenario(id=n, name=n, vehicle_delta={OP: op, FK: fk}, station_capacity_delta={"drill": machine} if machine else {},
                                 layout=p.layout if lay else None, layout_label="Alternatif 2" if lay else None)
            x = sim(thr, metres)
            out.append(ScenarioOutcome(scenario=s, sim=x, deltas=paired_deltas(base, x), layout_change=LayoutChange(
                moved_station_ids=list("abcdefg"), baseline_distance_m_per_hour=1540, distance_m_per_hour=528) if lay else None))
        return ScenarioExperiment(
            project_id=p.id, layout_id=p.layout.id, config=ScenarioExperimentConfig(replications=3, scenarios=[o.scenario for o in out]),
            baseline=ScenarioOutcome(scenario=None, sim=base), outcomes=out, ranking=list(names), findings=[], notes=[])
    return make


def before_cost_support(exp: ScenarioExperiment) -> ScenarioExperiment:
    """Maliyet hesabından önceki sürümün kaydettiği deney: tekrar başına yol verisi yok."""
    sim = exp.baseline.sim.model_copy(update={"replication_resources": []})
    return exp.model_copy(update={"baseline": exp.baseline.model_copy(update={"sim": sim})})


def _priced(demo, exp, cost=FULL):
    c = scenario_costs(exp, demo[0].model_copy(update={"cost": cost}))
    return c, {r.scenario_id: r for r in c.rows}


# --------------------------------------------------------------------------- el hesabı
def test_net_gain_is_additive_and_paired(demo, build):
    c, r = _priced(demo, build("op", "yerlesim"))
    x = r["op"]
    assert (x.output_per_hour, x.resources_per_hour, x.travel_per_hour) == pytest.approx((400, -250, -8))
    assert x.net_per_hour.mean == pytest.approx(142) and x.net_per_hour.significant
    ci = ttest_rel([140, 160, 126], [0, 0, 0]).confidence_interval(0.95)
    assert (x.net_per_hour.lo, x.net_per_hour.hi) == pytest.approx((ci.low, ci.high))
    y = r["yerlesim"]                                                           # kısalan yol kazanca eklenir
    assert (y.output_per_hour, y.resources_per_hour, y.travel_per_hour) == pytest.approx((100, 0, 34 / 3))
    assert y.net_per_hour.mean == pytest.approx(100 + 34 / 3)
    assert [i.scenario_id for i in c.rows] == ["op", "yerlesim"] and c.currency == "TRY"


def test_one_off_cost_and_payback(demo, build):
    _, r = _priced(demo, build("op", "yerlesim", "op+makine", "makine", "forklift"))
    assert r["op"].one_off == 0 and r["op"].payback_days is None                # yatırım yok
    lay = r["yerlesim"]
    assert lay.one_off == pytest.approx(7 * 10_000 + 10 * 7 * 200)              # taşıma + 10 saat duruşta 70 ürünün katkısı
    net = lay.net_per_hour
    assert (lay.payback_days.mean, lay.payback_days.lo, lay.payback_days.hi) == pytest.approx(
        (84_000 / net.mean / 8, 84_000 / net.hi / 8, 84_000 / net.lo / 8))
    assert r["op+makine"].payback_days.mean == pytest.approx(1_000_000 / 202 / 8)
    assert r["makine"].one_off == 1_000_000 and not r["makine"].net_per_hour.significant and r["makine"].payback_days is None
    assert r["forklift"].net_per_hour.mean == pytest.approx(-600) and r["forklift"].net_per_hour.significant
    assert r["forklift"].payback_days is None


def test_work_hours_only_rescale_payback(demo, build):
    exp = build("yerlesim")
    a, b = (_priced(demo, exp, FULL.model_copy(update={"work_hours_per_day": h}))[1]["yerlesim"] for h in (8, 16))
    assert a.net_per_hour == b.net_per_hour and b.payback_days.mean == pytest.approx(a.payback_days.mean / 2)


def test_removals_save_wages_but_sell_nothing(demo, build):
    cases = {"eksi": (-1, 0, -1, False, *BASE)}
    _, r = _priced(demo, build("eksi", cases=cases), FULL.model_copy(update={"machine_price": {}}))
    assert r["eksi"].resources_per_hour == 250 and r["eksi"].one_off == 0 and r["eksi"].missing == []


# --------------------------------------------------------------------------- eksik girdi: uydurma yok
@pytest.mark.parametrize(("field", "value", "scenario", "missing", "none"), [
    ("labor_cost_per_hour", None, "op", "Operatör (TRY/saat)", {"resources_per_hour", "net_per_hour", "payback_days"}),
    ("vehicle_cost_per_hour", {}, "forklift", "Forklift (TRY/saat)", {"resources_per_hour", "net_per_hour", "payback_days"}),
    ("machine_price", {}, "op+makine", "Ek makine: Drilling (TRY/adet)", {"one_off", "payback_days"}),
    ("relocation_cost_per_station", None, "yerlesim", "İstasyon taşıma (TRY/istasyon)", {"one_off", "payback_days"}),
    ("relocation_downtime_h", None, "yerlesim", "Taşıma sırasında duruş (saat)", {"one_off", "payback_days"}),
    ("margin_per_unit", None, "yerlesim", "Ürün başına katkı payı (TRY/adet)", {"output_per_hour", "net_per_hour", "one_off", "payback_days"}),
])
def test_missing_input_blocks_only_what_depends_on_it(demo, build, field, value, scenario, missing, none):
    c, r = _priced(demo, build(scenario), FULL.model_copy(update={field: value}))
    row = r[scenario]
    assert row.missing == [missing] and any(missing in n for n in c.notes)
    got = {k for k in ("output_per_hour", "resources_per_hour", "net_per_hour", "one_off") if getattr(row, k) is None}
    assert got == none - {"payback_days"} and row.payback_days is None


def test_zero_is_an_entered_value(demo, build):
    zero = FULL.model_copy(update={"relocation_cost_per_station": 0.0, "relocation_downtime_h": 0.0})
    _, r = _priced(demo, build("yerlesim"), zero)
    assert r["yerlesim"].one_off == 0 and r["yerlesim"].missing == []


def test_downtime_loss_needs_no_margin_when_there_is_no_downtime(demo, build):
    c = FULL.model_copy(update={"margin_per_unit": None, "relocation_downtime_h": 0.0})
    _, r = _priced(demo, build("yerlesim"), c)
    assert r["yerlesim"].one_off == 70_000


def test_nothing_entered_and_optional_road_cost(demo, build):
    exp = build("op")
    c, r = _priced(demo, exp, None)
    assert not c.entered and r["op"].net_per_hour is None and c.findings == []
    c, _ = _priced(demo, exp, CostConfig(cost_per_meter=ROAD))                  # demo: yalnız yol maliyeti var
    assert not c.entered
    c, r = _priced(demo, exp, FULL.model_copy(update={"cost_per_meter": {}}))
    assert c.entered and r["op"].net_per_hour.mean == pytest.approx(150) and r["op"].missing == []
    assert any("Yol maliyeti girilmedi" in n for n in c.notes)


def test_road_cost_is_translated_to_an_hour_of_movement(demo, build):
    """0,20 TRY/m zararsız görünür ama 2,5 m/s hızda saatte 1.800 TRY eder: ücret dahil edilmişse göze çarpsın."""
    c, _ = _priced(demo, build("op"))
    assert any("Forklift 1.800 TRY" in n and "iki kez sayılır" in n for n in c.notes)
    c, _ = _priced(demo, build("op"), FULL.model_copy(update={"cost_per_meter": {OP: 0.0, FK: 0.0}}))
    assert not any("iki kez sayılır" in n for n in c.notes)


def test_demo_road_cost_does_not_include_wages(demo):
    p, _ = demo
    hourly = {r.vehicle: p.cost.cost_per_meter[r.vehicle] * r.speed_mps * 3600 for r in p.sim_config.resources}
    assert hourly[OP] == 0 and 0 < hourly[FK] < 250 and p.cost.assumed          # yürümenin ücret dışında maliyeti yok


def test_break_even_margin_when_margin_is_unknown(demo, build):
    c, r = _priced(demo, build("op", "yerlesim", "makine"), FULL.model_copy(update={"margin_per_unit": None}))
    assert r["op"].break_even_margin == pytest.approx((250 + 8) / 2)
    assert r["yerlesim"].break_even_margin == 0                                 # saatlik maliyeti artırmıyor
    assert r["makine"].break_even_margin is None                                # üretim artışı anlamlı değil
    assert c.findings == ["Katkı payı girilmedi. Saatlik maliyetini karşılamak için ürün başına en az şu katkı payı gerekir: op 129 TRY."]


def test_experiment_saved_before_cost_support_is_refused(demo, build):
    assert scenario_costs(before_cost_support(build("op")), demo[0].model_copy(update={"cost": FULL})) is None


def test_road_cost_is_per_measured_hour(demo, build):
    """Yol, ısınma dışındaki sürede ölçülür: 10 saatlik koşunun ilk 2 saati ısınmaysa sonuç 8 saatlik koşuyla aynıdır."""
    exp = build("op")
    cfg = exp.baseline.sim.config.model_copy(update={"duration_s": 36_000.0, "warmup_s": 7_200.0})

    def shift(o):
        return o.model_copy(update={"sim": o.sim.model_copy(update={"config": cfg})})
    longer = exp.model_copy(update={"baseline": shift(exp.baseline), "outcomes": [shift(o) for o in exp.outcomes]})
    assert _priced(demo, longer)[1] == _priced(demo, exp)[1]


def test_uncertain_gain_has_no_payback_and_no_break_even(demo, build):
    """Ortalaması artı ama aralığı sıfırı içeren kazançtan ne geri ödeme ne de başabaş payı çıkarılır."""
    exp = build("x", cases={"x": (0, 0, 1, False, [6.0, 8.6, 8.0], BASE[1])})
    c, r = _priced(demo, exp)
    assert r["x"].net_per_hour.mean > 0 and not r["x"].net_per_hour.significant
    assert r["x"].payback_days is None and r["x"].break_even_margin is None and cost_rows(c, exp)[0][-1] == "belirsiz"
    assert c.findings == ["Girilen maliyetlerle hiçbir senaryo anlamlı net kazanç sağlamıyor."]


# --------------------------------------------------------------------------- bulgular
def test_best_option_and_what_extra_investment_buys(demo, build):
    """op+makine mevcut duruma göre 619 iş gününde kendini öder görünür; ama kazancın çoğu operatörden:
    makine parası op'a göre saatte yalnız 60 TRY getirir ve 2.083 iş gününde döner."""
    c, r = _priced(demo, build("op", "op+makine", "yerlesim"))
    assert r["op+makine"].net_per_hour.mean == pytest.approx(202) and r["op+makine"].payback_days.mean == pytest.approx(618.8, abs=0.1)
    assert c.findings == [
        "Girilen maliyetlerle net kazancı en yüksek: op+makine (+202 TRY/saat, %95 aralık +152 ile +252); "
        "tek seferlik 1.000.000 TRY yaklaşık 619 iş gününde geri döner.",
        "op seçeneğine ek olarak +1 makine (Drilling) saatte 60 TRY daha kazandırıyor (%95 aralık +10 ile +110); "
        "ek 1.000.000 TRY yaklaşık 2.083 iş gününde geri döner.",
        "Tek seferlik maliyetler hariç, op seçeneği yerlesim seçeneğine göre saatte 30,67 TRY daha fazla kazandırıyor "
        "(%95 aralık +27,80 ile +33,54)."]
    assert c.headline == c.findings[:2]                                         # özet, en iyi seçeneğin ek yatırımını da söyler
    c, _ = _priced(demo, build("op", "yerlesim"))
    assert c.headline == c.findings[:1] and "op (" in c.headline[0]


def test_unclear_and_losing_extra_investment(demo, build):
    cases = {**CASES, "op+makine": (1, 0, 1, False, *ONE_OP)}                   # makine op'un üstüne hiçbir şey katmıyor
    c, _ = _priced(demo, build("op", "op+makine", cases=cases))
    assert ("op seçeneğine ek olarak +1 makine (Drilling) için net kazanç farkı belirsiz; ek yatırımın (1.000.000 TRY) "
            "geri döneceği gösterilemiyor.") in c.findings
    cases["op+fk"] = (1, 1, 0, False, *ONE_OP)
    c, _ = _priced(demo, build("op", "op+fk", cases=cases))
    assert "op seçeneğine ek olarak +1 forklift saatte 600 TRY kaybettiriyor (%95 aralık -600 ile -600)." in c.findings


def test_only_the_extra_part_of_the_investment_counts(demo, build):
    """İki seçenek de aynı yerleşim yatırımını içeriyorsa, operatör eklemek ek yatırım istemez."""
    cases = {**CASES, "op+yerlesim": (1, 0, 0, True, [9.0, 10.1, 10.9], [400, 480, 400])}
    c, r = _priced(demo, build("yerlesim", "op+yerlesim", cases=cases))
    assert r["yerlesim"].one_off == r["op+yerlesim"].one_off > 0
    assert c.findings[1] == "yerlesim seçeneğine ek olarak +1 operatör saatte 250 TRY daha kazandırıyor (%95 aralık +250 ile +250)."
    cases["op"] = (1, 0, 0, False, [8.9, 10.0, 10.8], BASE[1])
    c, r = _priced(demo, build("op", "op+yerlesim", cases=cases))
    assert c.findings[1].startswith("op seçeneğine ek olarak yeni yerleşim (Alternatif 2) saatte ") and c.findings[1].endswith("geri döner.")


def test_missing_investment_is_said_in_the_finding(demo, build):
    c, _ = _priced(demo, build("op", "op+makine"), FULL.model_copy(update={"machine_price": {}}))
    assert c.findings[0].endswith("(+202 TRY/saat, %95 aralık +152 ile +252); tek seferlik maliyeti girilmedi.")
    assert c.findings[1].endswith("(%95 aralık +10 ile +110); ek yatırım tutarı girilmedi.")


def test_equal_options_are_not_ranked(demo, build):
    cases = {**CASES, "op": (1, 0, 0, False, [6.6, 7.5, 8.45], [400, 480, 400])}
    c, _ = _priced(demo, build("op", "yerlesim", cases=cases), FULL.model_copy(update={"labor_cost_per_hour": 0.0}))
    assert c.findings[-1] == "op ile yerlesim arasında saatlik net kazanç açısından anlamlı fark yok (tek seferlik maliyetler hariç)."


def test_no_option_pays(demo, build):
    c, _ = _priced(demo, build("makine", "forklift"))
    assert c.findings[0] == "Girilen maliyetlerle hiçbir senaryo anlamlı net kazanç sağlamıyor."


# --------------------------------------------------------------------------- alanlar, okuma/yazma, gösterim
def test_only_relevant_fields_are_asked(demo, build):
    def keys(*n):
        return [f.key for f in cost_fields(build(*n), demo[0])]

    always_last = ["cost_per_meter.operator", "cost_per_meter.forklift", "work_hours_per_day"]
    assert keys("op") == ["margin_per_unit", "labor_cost_per_hour", *always_last]
    assert keys("op+makine", "yerlesim", "forklift") == [
        "margin_per_unit", "labor_cost_per_hour", "vehicle_cost_per_hour.forklift", "machine_price.drill",
        "relocation_cost_per_station", "relocation_downtime_h", *always_last]
    assert all(f.help and "TRY" in f.label or f.key in ("work_hours_per_day", "relocation_downtime_h") for f in cost_fields(build("op"), demo[0]))


def test_reading_and_writing_values_keeps_the_rest():
    c = with_costs(FULL, {"labor_cost_per_hour": 300.0, "machine_price.cut": 5.0, "vehicle_cost_per_hour.forklift": None,
                          "relocation_downtime_h": None}, assumed=True)
    assert (read_cost(c, "labor_cost_per_hour"), read_cost(c, "machine_price.cut"), read_cost(c, "machine_price.drill")) == (300, 5, 1_000_000)
    assert read_cost(c, "vehicle_cost_per_hour.forklift") is None and c.relocation_downtime_h is None
    assert c.margin_per_unit == 200 and c.assumed and FULL.labor_cost_per_hour == 250
    new = with_costs(None, {"margin_per_unit": 1.0, "work_hours_per_day": None}, assumed=False)
    assert new.margin_per_unit == 1 and new.work_hours_per_day == 8 and new.currency == "TRY"      # boş bırakılan gün 8 saate döner
    assert read_cost(None, "margin_per_unit") is None and read_cost(None, "work_hours_per_day") == 8       # hesapta kullanılan değer


@pytest.mark.parametrize("bad", [{"margin_per_unit": -1.0}, {"machine_price.drill": float("nan")}, {"cost_per_meter.forklift": -0.1},
                                 {"work_hours_per_day": 25.0}, {"labor_cost_per_hour": float("inf")}])
def test_impossible_values_are_rejected(bad):
    with pytest.raises(ValidationError):
        with_costs(None, bad, assumed=False)


def test_operator_wage_has_one_place():
    with pytest.raises(ValidationError, match="labor_cost_per_hour"):
        CostConfig(vehicle_cost_per_hour={OP: 250})


def test_display_rows(demo, build):
    exp = build("op", "yerlesim", "makine", "forklift")
    c, _ = _priced(demo, exp)
    rows = {x[0]: x[1:] for x in cost_rows(c, exp)}
    assert len(cost_columns(c)) == 7 and "TRY/saat" in cost_columns(c)[1]
    assert rows["op"] == ["+400", "-250", "-8", "+142 [+100; +184]", "0", "hemen"]
    assert rows["yerlesim"] == ["+100", "0", "+11", "+111 [+67; +156]", "84.000", "94 (67–158)"]
    assert rows["makine"] == ["0", "0", "0", "belirsiz: 0 [-50; +50]", "1.000.000", "belirsiz"]
    assert rows["forklift"][5] == "kazandırmıyor"
    c, _ = _priced(demo, exp, FULL.model_copy(update={"labor_cost_per_hour": None, "machine_price": {}}))
    rows = {x[0]: x[1:] for x in cost_rows(c, exp)}
    assert rows["op"][1] == "girilmedi" and rows["op"][3] == "—" and rows["makine"][4] == "girilmedi"


def test_money_format():
    assert [money(x) for x in (0, 1234.4, 999_999.6, 84.5, -250)] == ["0", "1.234", "1.000.000", "84,50", "-250"]
    assert [money(x, True) for x in (0.0, 1234.4, -0.004, -12.5)] == ["0", "+1.234", "0", "-12,50"]
    assert [money(x, True, nd=0) for x in (11.3, -0.4, 60)] == ["+11", "0", "+60"]      # sütun içinde aynı basamak


# --------------------------------------------------------------------------- motor ve gerçek deney
def test_engine_keeps_travel_per_replication(demo):
    p, routes = demo
    r = run_simulation(p, routes, p.sim_config.model_copy(update={"replications": 4, "processing_variability": "triangular(±%20)"}),
                       record_events=False)
    assert len(r.replication_resources) == 4
    for k, res in zip(r.replication_kpis, r.replication_resources, strict=True):
        assert sum(x.distance_m for x in res) == pytest.approx(k.total_travel_distance_m)
        assert sum(x.empty_travel_m for x in res) == pytest.approx(k.empty_travel_distance_m)
    for j, x in enumerate(r.resources):
        assert x.distance_m == pytest.approx(sum(rep[j].distance_m for rep in r.replication_resources) / 4)
    assert run_simulation(p, routes, p.sim_config).replication_resources == []  # tek koşuda gereksiz kopya yok


def test_real_experiment_matches_independent_calculation(demo):
    """Senaryo, deney kodu kullanılmadan elle kurulur; aralık SciPy'nin eşleştirilmiş t testinden gelir."""
    p, routes = demo
    cost = CostConfig(cost_per_meter={OP: 0.05, FK: 0.20}, labor_cost_per_hour=250, margin_per_unit=150)
    exp = run_scenario_experiment(p, routes, ScenarioExperimentConfig(replications=6, scenarios=[
        ResourceScenario(id="op", name="op", vehicle_delta={OP: 1})]))
    row = scenario_costs(exp, p.model_copy(update={"cost": cost})).rows[0]
    cfg = p.sim_config.model_copy(update={"processing_variability": "triangular(±%20)"})
    three = cfg.model_copy(update={"resources": [r.model_copy(update={"count": 3}) if r.vehicle == OP else r for r in cfg.resources]})

    def profit(c, wage):
        out = []
        for seed in range(42, 48):                                              # her tekrar ayrı, tek koşuluk simülasyon
            r = run_simulation(p, routes, c.model_copy(update={"seed": seed}), record_events=False)
            road = sum((x.distance_m + x.empty_travel_m) * cost.cost_per_meter[x.vehicle] for x in r.resources) / 8
            out.append(150 * r.kpis.throughput_per_hour - road - wage)
        return out

    a, b = profit(cfg, 0), profit(three, 250)
    ci = ttest_rel(b, a).confidence_interval(0.95)
    assert (row.net_per_hour.mean, row.net_per_hour.lo, row.net_per_hour.hi) == pytest.approx(
        ((sum(b) - sum(a)) / 6, ci.low, ci.high))


def test_random_costs_stay_consistent(demo, build):
    """Boş, sıfır ve uç değerlerde: kalemler net kazanca toplanır, eksik girdi adıyla bildirilir, metinde None veya nan çıkmaz."""
    exp, rng = build(*CASES), random.Random(7)
    keys = [f.key for f in cost_fields(exp, demo[0]) if f.key != "work_hours_per_day"]
    for _ in range(300):
        c, _ = _priced(demo, exp, with_costs(None, {k: rng.choice([None, 0.0, 1e-6, rng.uniform(0, 1000), 10 ** rng.uniform(3, 9)])
                                                    for k in keys}, assumed=True))
        for r in c.rows:
            assert bool(r.missing) == (r.net_per_hour is None or r.one_off is None)
            if r.net_per_hour:
                parts = (r.output_per_hour, r.resources_per_hour, r.travel_per_hour)
                assert sum(parts) == pytest.approx(r.net_per_hour.mean, abs=1e-9 * (1 + sum(map(abs, parts))))
            if r.payback_days:
                assert r.one_off > 0 and r.net_per_hour.lo > 0 and r.payback_days.lo <= r.payback_days.mean <= r.payback_days.hi
        assert not re.search(r"None|nan|inf\b", " ".join([*c.findings, *c.notes, *map(str, cost_rows(c, exp))]))


# --------------------------------------------------------------------------- servis, API, asistan
@pytest.fixture
def db(tmp_path):
    configure_database(f"sqlite:///{tmp_path / 'c.db'}")
    p = services.ensure_demo_project()
    yield p
    configure_database("sqlite:///:memory:")


def _run_op(pid, reps=3):
    return services.run_scenario_experiment_for(pid, ScenarioExperimentConfig(replications=reps, scenarios=[
        ResourceScenario(id="op", name="+1 operatör", vehicle_delta={OP: 1})]))[1]


def test_saving_costs_touches_nothing_else_and_reprices_the_stored_experiment(db):
    exp = _run_op(db.id)
    assert services.get_scenario_costs(db.id).entered is False
    services.save_costs(db.id, FULL)
    after = services.get_project(db.id)
    assert after.cost == FULL and after.model_copy(update={"cost": db.cost}) == db
    assert len(services.list_layout_versions(db.id)) == 1
    assert services.get_latest_scenario_experiment(db.id)[1] == exp             # simülasyon yeniden çalışmadı
    a = services.get_scenario_costs(db.id)
    assert a == scenario_costs(exp, after) and a.rows[0].net_per_hour is not None
    services.save_costs(db.id, with_costs(FULL, {"labor_cost_per_hour": 350.0}, assumed=False))
    b = services.get_scenario_costs(db.id)
    assert b.rows[0].net_per_hour.mean == pytest.approx(a.rows[0].net_per_hour.mean - 100)
    with pytest.raises(services.NotFoundError):
        services.save_costs("yok", FULL)


def test_costs_over_the_api(db, monkeypatch):
    from backend.main import app

    c = TestClient(app)
    assert c.get(f"/projects/{db.id}/resource-scenarios/costs").status_code == 404
    _run_op(db.id)
    r = c.put(f"/projects/{db.id}/cost", json={"labor_cost_per_hour": 250, "margin_per_unit": 150, "assumed": False})
    assert r.status_code == 200 and r.json()["labor_cost_per_hour"] == 250
    r = c.get(f"/projects/{db.id}/resource-scenarios/costs")
    assert r.status_code == 200 and r.json() == services.get_scenario_costs(db.id).model_dump(mode="json")
    assert c.put(f"/projects/{db.id}/cost", json={"margin_per_unit": -5}).status_code == 422
    assert c.put("/projects/yok/cost", json={}).status_code == 404
    assert services.get_project(db.id).cost.margin_per_unit == 150              # reddedilen istek bir şey değiştirmedi
    exp_id, exp = services.get_latest_scenario_experiment(db.id)
    monkeypatch.setattr(services, "get_latest_scenario_experiment", lambda *a, **k: (exp_id, before_cost_support(exp)))
    r = c.get(f"/projects/{db.id}/resource-scenarios/costs")
    assert r.status_code == 422 and NEEDS_RERUN in r.json()["detail"]


def test_assistant_reports_costs_but_never_invents_them(db, tmp_path):
    from backend.agent.tool_executor import ToolExecutor
    from backend.agent.tool_registry import ToolContext

    ex = ToolExecutor(ToolContext(project_id=db.id, artifact_dir=tmp_path))
    args = {"replications": 3, "scenarios": [{"operator_delta": 1}]}
    costs = ex.execute("t", "run_resource_scenarios", args).data["costs"]
    assert costs["entered"] is False and "rows" not in costs and "findings" not in costs
    assert costs["missing"] == ["Ürün başına katkı payı (TRY/adet)", "Operatör (TRY/saat)"]
    services.save_costs(db.id, FULL)
    costs = ex.execute("t", "run_resource_scenarios", args).data["costs"]
    assert costs == services.get_scenario_costs(db.id).model_dump(mode="json")
    assert costs["entered"] and costs["rows"][0]["net_per_hour"]["mean"] != 0
