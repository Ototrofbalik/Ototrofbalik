"""Senaryo figürü: değerler deney nesnesinden, sıra ranking'den, renk anlamlılıktan gelir."""
from __future__ import annotations

import pytest

from backend import theme
from backend.analytics.scenario_figures import signed, throughput_figure, verdict
from backend.demo.demo_factory import build_demo_project
from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import ScenarioExperimentConfig
from backend.simulation.engine import run_simulation
from backend.simulation.experiments import run_scenario_experiment, suggest_scenarios


@pytest.fixture(scope="module")
def demo():
    p = build_demo_project()
    routes = compute_routes(p.layout, p.flow_edges or derive_flow_edges(p))
    sims = suggest_scenarios(p, run_simulation(p, routes))
    return p, run_scenario_experiment(p, routes, ScenarioExperimentConfig(scenarios=sims))


def test_order_values_and_colors(demo):
    p, exp = demo
    fig = throughput_figure(exp, p.layout)
    assert [t.meta for t in fig.data] == exp.ranking
    assert [t.y[0] for t in fig.data] == sorted((t.y[0] for t in fig.data), reverse=True)     # en iyi üstte
    by_id = {o.scenario.id: o for o in exp.outcomes}
    for t in fig.data:
        d = by_id[t.meta].delta("throughput_per_hour")
        assert t.x[0] == d.mean
        assert t.error_x.array[0] == pytest.approx(d.hi - d.mean)
        assert t.error_x.arrayminus[0] == pytest.approx(d.mean - d.lo)
        want = theme.FOG if not d.significant else (theme.BLUE if d.mean > 0 else theme.ALERT)
        assert t.marker.color == t.error_x.color == want
    assert "adet/saat" in fig.layout.title.text and "adet/saat" in fig.layout.xaxis.title.text
    assert fig.layout.shapes[0].x0 == 0                        # sıfır çizgisi


def test_three_verdicts_have_three_colors(demo):
    """Renk kuralı deney sonucundan bağımsız sınanır: anlamlılık ve yön elle değiştirilir."""
    p, exp = demo
    cases = [(True, 1.0, theme.BLUE), (False, 1.0, theme.FOG), (True, -1.0, theme.ALERT)]
    outcomes = []
    for o, (sig, mean, _) in zip(exp.outcomes, cases, strict=False):
        d = o.delta("throughput_per_hour").model_copy(update={"significant": sig, "mean": mean})
        outcomes.append(o.model_copy(update={"deltas": [d]}))
    exp3 = exp.model_copy(update={"outcomes": outcomes, "ranking": [o.scenario.id for o in outcomes]})
    assert [t.marker.color for t in throughput_figure(exp3, p.layout).data] == [c for *_, c in cases]


def _label_lines(demo, name: str) -> list[str]:
    """İlk senaryoya bu ad verilince figürde yazan ad satırları (son satır sonuçtur, alınmaz)."""
    p, exp = demo
    first = exp.outcomes[0]
    renamed = first.model_copy(update={"scenario": first.scenario.model_copy(update={"name": name})})
    fig = throughput_figure(exp.model_copy(update={"outcomes": [renamed, *exp.outcomes[1:]]}), p.layout)
    return fig.layout.annotations[exp.ranking.index(first.scenario.id)].text.split("<br>")[:-1]


@pytest.mark.parametrize("name", [
    "+1 operatör, +1 forklift, +2 makine (Quality Control), +1 makine (Raw Material)",
    "+1 makine (Kalite kontrol ve son ölçüm istasyonu numara 12)",      # parantez tek satıra sığmaz
])
def test_long_names_are_wrapped_not_truncated(demo, name):
    lines = _label_lines(demo, name)
    assert len(lines) > 1 and " ".join(lines) == name and max(map(len, lines)) <= 40


def test_short_parenthesis_stays_on_one_line(demo):
    assert _label_lines(demo, "+1 operatör, yeni yerleşim (Alternatif 2)") == ["+1 operatör, yeni yerleşim", "(Alternatif 2)"]


def test_verdict_and_formatting(demo):
    _, exp = demo
    d = exp.outcomes[0].delta("throughput_per_hour")
    assert verdict(d.model_copy(update={"significant": False, "mean": 5.0})) == "belirsiz"
    assert verdict(d.model_copy(update={"significant": True, "mean": -1.0})) == "kötüleşme"
    assert verdict(d.model_copy(update={"significant": True, "mean": 1.0})) == "iyileşme"
    assert signed(3.6625) == "+3,66" and signed(-0.0017) == "-0,002" and signed(0.0) == "+0,00"
