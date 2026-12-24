"use client";

import { useState } from "react";
import { Card } from "../../components/ui";

type Report = { summary: Record<string, unknown>; cases: Record<string, unknown>[] };
const fields = [
  ["cases_requested", "Requested intents"],
  ["cases_run", "Cases attempted"],
  ["streams_completed", "Completed streams"],
  ["average_latency_ms", "Average latency (ms)"],
  ["average_dispatched_tools", "Average dispatched tools"],
  ["menu_rows_inspected", "Menu rows inspected"],
  ["observed_diet_violations", "Observed diet violations"],
  ["observed_allergen_violations", "Observed allergen violations"],
  ["task_success_rate", "Task success rate"],
  ["model_cost", "Model cost"],
];

export default function Evaluation() {
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  async function read(file: File | undefined) {
    setReport(null); setError("");
    if (!file) return;
    try {
      if (file.size > 20_000_000) throw Error();
      const value = JSON.parse(await file.text()) as Report;
      if (!value || typeof value.summary !== "object" || !value.summary ||
          !Array.isArray(value.cases) || value.cases.length > 40 ||
          !value.cases.every(row => row && typeof row === "object")) throw Error();
      setReport(value);
    } catch { setError("Choose a valid Genie evaluation JSON report."); }
  }
  return <main className="evaluation">
    <a href="/">← Back to Genie</a>
    <h1>Genie Benchmark</h1>
    <p>Load the real report produced by the isolated evaluation runner. The file stays in your browser.</p>
    <label>Evaluation JSON<input type="file" accept=".json,application/json" onChange={e => void read(e.target.files?.[0])}/></label>
    {error && <p role="alert" className="notice">{error}</p>}
    {report && <>
      <div className="result-grid">{fields.map(([key, label]) => {
        const value = report.summary[key];
        return <Card key={key}><span className="muted">{label}</span><h2>{typeof value === "number" && Number.isFinite(value) ? value : "Not measured"}</h2></Card>;
      })}</div>
      <p className="muted">Coverage: {typeof report.summary.coverage_rate === "number"
        ? (report.summary.coverage_rate * 100).toFixed(1) + "%" : "Not measured"}.
        Model groups are latest-attempt counts, not a comparative benchmark.</p>
      {report.summary.models !== null && typeof report.summary.models === "object" &&
        !Array.isArray(report.summary.models) &&
        <Card><h2>Model groups</h2>{Object.entries(report.summary.models).map(([model, value]) => {
          const metrics = value && typeof value === "object" ? value as Record<string, unknown> : {};
          return <p key={model}>{model}: {typeof metrics.streams_completed === "number" ? metrics.streams_completed : "?"} completed / {typeof metrics.cases_run === "number" ? metrics.cases_run : "?"} attempted</p>;
        })}</Card>}
      <p className="muted">Stream completion is not task success. Menu observations do not certify cross-contamination safety.</p>
      <Card><h2>Actual case traces</h2>{report.cases.map((row,i) => <details key={i} className="trace">
        <summary>{typeof row.id === "string" ? row.id : "Case " + (i+1)} · {row.stream_completed === true ? "Completed" : "Incomplete"}</summary>
        <pre className="report-json">{JSON.stringify(row,null,2)}</pre>
      </details>)}</Card>
    </>}
  </main>;
}
