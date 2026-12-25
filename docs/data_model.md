# Veri Modeli
Tek doğruluk kaynağı: `backend/schemas/`. Birimler: metre, saniye; orijin sol-alt.

- **Layout**: Facility, Workstation (konum, ebat, rotasyon, giriş/çıkış ofseti, süreç parametreleri), Corridor (polyline, genişlik, tek yön, araç izni), Obstacle.
- **Akış**: Product → RouteStep; FlowEdge (From-To); Route/RouteSet (ağ mesafesi, `mode` network/euclidean/manhattan, `leg` loaded/pickup/work); FlowMetrics.
- **Simülasyon**: SimConfig (`failures`: istasyon kimliği -> MachineFailure; kaydı olmayan istasyon hiç bozulmaz), ResourceConfig, CostConfig (opsiyonel; boş alan "girilmedi" demektir), EventRecord, SimKPIs, StationStats (arıza sayısı, arızada geçen pay ve süre sonunda hâlâ kuyrukta olanları da sayan bekleme dahil), SimResult (CI, not_modelled, empty_routes, birden çok tekrarda `replication_kpis` ve `replication_resources`).
- **Kaynak ve yerleşim senaryoları**: ResourceScenario (adet farkları ve/veya tam `layout`), ScenarioExperimentConfig, PairedDelta (eşleştirilmiş %95 aralık), LayoutChange (taşınan istasyonlar, D_total önce/sonra), ScenarioOutcome, ScenarioExperiment. ScenarioCosts / ScenarioCost / Interval saklanmaz; kayıtlı deney ve güncel `CostConfig`'ten her istekte hesaplanır.
- **Optimizasyon**: OptimizationConfig, LayoutAlternative, OptimizationResult, ScenarioComparison (`mismatch`: iki koşunun modeli farklıysa nedeni).
- **Agent**: ToolResult, PendingChange, ToolCallRecord, GeminiStatus, AgentReply.
- **Veritabanı** (SQLAlchemy, SQLite varsayılan): projects, facilities, layouts, workstations, corridors, obstacles, products, process_routes, simulation_scenarios, simulation_runs, movement_events, simulation_metrics, scenario_experiments, optimization_results, agent_tasks, reports. Layout sürümlenir (`version`, `parent_id`); eski analizler silinmez.
