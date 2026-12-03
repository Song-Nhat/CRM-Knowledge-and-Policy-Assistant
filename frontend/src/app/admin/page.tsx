"use client";

import { useState } from "react";

import {
  exportOpenHandover,
  getAdminOpsSummary,
  getMonthlyCostMeter,
  importCsvBatch,
  listQuarantineItems,
  withdrawPolicyImmediately,
} from "../../lib/api";
import type {
  AdminOpsSummary,
  CostMeterSummary,
  CsvValidationReport,
  OpenExportBundle,
  QuarantineItem,
} from "../../types/answer";

function calcPercent(used: number, quota: number): number {
  if (quota <= 0) return 0;
  return Math.min(100, Math.round((used / quota) * 100));
}

export default function AdminConsolePage() {
  const [summary, setSummary] = useState<AdminOpsSummary | null>(null);
  const [costMeter, setCostMeter] = useState<CostMeterSummary | null>(null);
  const [quarantine, setQuarantine] = useState<QuarantineItem[]>([]);
  const [importReport, setImportReport] = useState<CsvValidationReport | null>(null);
  const [handoverBundle, setHandoverBundle] = useState<OpenExportBundle | null>(null);

  const [sourceType, setSourceType] = useState<"passages" | "critical_fields">("passages");
  const [batchType, setBatchType] = useState<"snapshot" | "delta">("snapshot");
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [manifestFile, setManifestFile] = useState<File | null>(null);

  const [withdrawVersionId, setWithdrawVersionId] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");
  const [message, setMessage] = useState<string | null>(null);

  async function loadSummary() {
    try {
      const data = await getAdminOpsSummary();
      setSummary(data);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Yêu cầu quyền Steward/Owner/Admin.");
    }
  }

  async function loadCostMeter() {
    try {
      const data = await getMonthlyCostMeter();
      setCostMeter(data);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Không thể tải Cost Meter (OPS 06).");
    }
  }

  async function loadQuarantine() {
    try {
      const items = await listQuarantineItems();
      setQuarantine(items);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Không thể tải danh sách cách ly.");
    }
  }

  async function handleCsvImport() {
    if (!csvFile || !manifestFile || !idempotencyKey.trim()) {
      setMessage("Vui lòng chọn file CSV, manifest và nhập idempotency key.");
      return;
    }
    try {
      const report = await importCsvBatch({
        sourceType,
        batchType,
        idempotencyKey: idempotencyKey.trim(),
        file: csvFile,
        manifestFile,
      });
      setImportReport(report);
      setMessage(
        `Import ${report.source_type} (${report.batch_type}): ` +
          `chấp nhận ${report.accepted_rows}/${report.received_rows}, cách ly ${report.quarantined_rows}.`
      );
      await loadQuarantine();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Không thể import CSV.");
    }
  }

  async function handleExportHandover() {
    try {
      const bundle = await exportOpenHandover();
      setHandoverBundle(bundle);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Không thể xuất gói bàn giao mở.");
    }
  }

  async function handleInstantWithdraw() {
    if (!withdrawVersionId.trim() || !withdrawReason.trim()) return;
    try {
      const result = await withdrawPolicyImmediately(withdrawVersionId, withdrawReason);
      setMessage(
        `Đã thu hồi ngay ${withdrawVersionId} (trạng thái: ${result.status}, ` +
          `đánh dấu stale: ${result.stale_answers_marked}).`
      );
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Không thể thu hồi chính sách.");
    }
  }

  return (
    <div style={{ display: "grid", gap: 16 }}>
      {message && (
        <div
          role="status"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--info-bg)",
            borderColor: "var(--info-border)",
            color: "var(--info-fg)",
            padding: "10px 14px",
            fontSize: 13,
          }}
        >
          {message}
        </div>
      )}

      <section className="ckpa-card" style={{ display: "grid", gap: 14 }}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 10,
          }}
        >
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>Thông số Base Scope</h2>
          <button type="button" onClick={loadSummary} className="ckpa-btn ckpa-btn-secondary">
            Tải cấu hình vận hành
          </button>
        </div>

        {summary && (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
              gap: 12,
            }}
          >
            <div className="ckpa-card" style={{ background: "var(--bg-canvas)", padding: 12 }}>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Múi giờ &amp; Streaming</div>
              <div style={{ fontWeight: 600, fontSize: 14, marginTop: 4 }}>{summary.timezone}</div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                Streaming: {summary.answer_streaming_enabled ? "ON" : "OFF (KNW 04)"}
              </div>
            </div>

            <div className="ckpa-card" style={{ background: "var(--bg-canvas)", padding: 12 }}>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Giới hạn Corpus</div>
              <div className="mono" style={{ fontWeight: 600, fontSize: 14, marginTop: 4 }}>
                {summary.corpus_max_documents} docs · {summary.corpus_max_passages} đoạn
              </div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                {summary.corpus_max_critical_fields} critical fields
              </div>
            </div>

            <div className="ckpa-card" style={{ background: "var(--bg-canvas)", padding: 12 }}>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Giới hạn Pilot</div>
              <div className="mono" style={{ fontWeight: 600, fontSize: 14, marginTop: 4 }}>
                {summary.pilot_max_named_users} người dùng
              </div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                {summary.pilot_max_concurrent_sessions} phiên đồng thời
              </div>
            </div>

            <div className="ckpa-card" style={{ background: "var(--bg-canvas)", padding: 12 }}>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Ngưỡng Snapshot Age</div>
              <div className="mono" style={{ fontWeight: 600, fontSize: 14, marginTop: 4 }}>
                &gt; {summary.snapshot_staleness_threshold_hours} giờ
              </div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                Cảnh báo dữ liệu cũ
              </div>
            </div>
          </div>
        )}
      </section>

      <section className="ckpa-card" style={{ display: "grid", gap: 14 }}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 10,
          }}
        >
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>Cost Meter (OPS 06)</h2>
          <button type="button" onClick={loadCostMeter} className="ckpa-btn ckpa-btn-secondary">
            Tải Cost Meter
          </button>
        </div>

        {costMeter && (
          <div style={{ display: "grid", gap: 12 }}>
            <div style={{ display: "grid", gap: 6 }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                <span>Gói trả lời ({costMeter.month_key})</span>
                <span className="mono">
                  {costMeter.total_packages} / {costMeter.package_quota}
                </span>
              </div>
              <div className="ckpa-progress">
                <div
                  className="ckpa-progress-fill"
                  style={{
                    width: `${calcPercent(costMeter.total_packages, costMeter.package_quota)}%`,
                  }}
                />
              </div>
            </div>

            <div style={{ display: "grid", gap: 6 }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                <span>Lượt gọi LLM</span>
                <span className="mono">
                  {costMeter.total_llm_calls} / {costMeter.llm_call_quota}
                </span>
              </div>
              <div className="ckpa-progress">
                <div
                  className="ckpa-progress-fill"
                  style={{
                    width: `${calcPercent(costMeter.total_llm_calls, costMeter.llm_call_quota)}%`,
                  }}
                />
              </div>
            </div>

            <div style={{ display: "flex", gap: 10, flexWrap: "wrap", fontSize: 12.5 }}>
              <span className="ckpa-chip mono">
                Input tokens: {costMeter.total_input_tokens.toLocaleString()}
              </span>
              <span className="ckpa-chip mono">
                Output tokens: {costMeter.total_output_tokens.toLocaleString()}
              </span>
              <span className="ckpa-chip mono">Hold: {costMeter.hold_count}</span>
              <span className="ckpa-chip mono">Error: {costMeter.error_count}</span>
            </div>
          </div>
        )}
      </section>

      <section className="ckpa-card" style={{ display: "grid", gap: 14 }}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 10,
          }}
        >
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>
            CSV Import (passages / critical_fields) &amp; Quarantine
          </h2>
          <button type="button" onClick={loadQuarantine} className="ckpa-btn ckpa-btn-secondary">
            Tải hàng đợi cách ly
          </button>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
            gap: 10,
          }}
        >
          <select
            className="ckpa-input"
            aria-label="Loại nguồn CSV"
            value={sourceType}
            onChange={(e) => setSourceType(e.target.value as "passages" | "critical_fields")}
          >
            <option value="passages">passages</option>
            <option value="critical_fields">critical_fields</option>
          </select>

          <select
            className="ckpa-input"
            aria-label="Loại batch CSV"
            value={batchType}
            onChange={(e) => setBatchType(e.target.value as "snapshot" | "delta")}
          >
            <option value="snapshot">snapshot</option>
            <option value="delta">delta</option>
          </select>

          <input
            type="text"
            className="ckpa-input"
            aria-label="Idempotency key"
            placeholder="Idempotency key..."
            value={idempotencyKey}
            onChange={(e) => setIdempotencyKey(e.target.value)}
          />
        </div>

        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
          <label style={{ fontSize: 12.5, display: "grid", gap: 4 }}>
            <span>File CSV</span>
            <input
              type="file"
              accept=".csv"
              onChange={(e) => setCsvFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <label style={{ fontSize: 12.5, display: "grid", gap: 4 }}>
            <span>Manifest JSON</span>
            <input
              type="file"
              accept=".json"
              onChange={(e) => setManifestFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <button type="button" onClick={handleCsvImport} className="ckpa-btn ckpa-btn-primary">
            Import CSV
          </button>
        </div>

        {importReport && (
          <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }} className="mono">
            Batch {importReport.batch_id ?? "—"} · Accepted: {importReport.accepted_rows} · Rejected:{" "}
            {importReport.rejected_rows} · Quarantined: {importReport.quarantined_rows}
          </div>
        )}

        {quarantine.length > 0 && (
          <div style={{ display: "grid", gap: 8 }}>
            {quarantine.map((item) => (
              <div
                key={item.id}
                className="ckpa-card"
                style={{ background: "var(--bg-canvas)", padding: "10px 12px", display: "grid", gap: 4 }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                  <code className="mono" style={{ fontSize: 12.5, fontWeight: 600 }}>
                    Batch {item.batch_id} · Row #{item.row_number}
                    {item.record_id ? ` · ${item.record_id}` : ""}
                  </code>
                  <span
                    className="ckpa-pill"
                    style={{
                      backgroundColor: item.resolved ? "var(--ok-bg)" : "var(--warn-bg)",
                      color: item.resolved ? "var(--ok-fg)" : "var(--warn-fg)",
                    }}
                  >
                    {item.reason_code}
                  </span>
                </div>
                <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                  {item.reason_detail}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="ckpa-card" style={{ display: "grid", gap: 12 }}>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 10,
          }}
        >
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>Bàn giao mở (OPS 08)</h2>
          <button
            type="button"
            onClick={handleExportHandover}
            className="ckpa-btn ckpa-btn-secondary"
          >
            Xuất bàn giao mở (OPS 08)
          </button>
        </div>

        {handoverBundle && (
          <pre
            className="mono"
            style={{
              margin: 0,
              padding: 12,
              borderRadius: 8,
              background: "var(--bg-canvas)",
              border: "1px solid var(--border-subtle)",
              fontSize: 12,
              overflowX: "auto",
            }}
          >
            {JSON.stringify(
              {
                schema_version: handoverBundle.schema_version,
                included_datasets: handoverBundle.included_datasets,
                record_counts: handoverBundle.record_counts,
              },
              null,
              2
            )}
          </pre>
        )}
      </section>

      <section
        className="ckpa-card"
        style={{
          borderColor: "var(--danger-border)",
          backgroundColor: "var(--danger-bg)",
          display: "grid",
          gap: 12,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600, color: "var(--danger-fg)" }}>
            Danger Zone · Thu hồi khẩn cấp
          </h2>
          <span
            className="ckpa-pill"
            style={{ backgroundColor: "#fff", color: "var(--danger-fg)" }}
          >
            SLA ≤ 5 phút
          </span>
        </div>

        <div style={{ display: "grid", gap: 10, maxWidth: 520 }}>
          <input
            type="text"
            className="ckpa-input"
            aria-label="Policy Version ID"
            placeholder="Policy Version ID (VD: PVER-001)"
            value={withdrawVersionId}
            onChange={(e) => setWithdrawVersionId(e.target.value)}
            style={{ backgroundColor: "#fff" }}
          />
          <input
            type="text"
            className="ckpa-input"
            aria-label="Lý do thu hồi bắt buộc"
            placeholder="Lý do thu hồi bắt buộc..."
            value={withdrawReason}
            onChange={(e) => setWithdrawReason(e.target.value)}
            style={{ backgroundColor: "#fff" }}
          />
          <div>
            <button
              type="button"
              onClick={handleInstantWithdraw}
              className="ckpa-btn ckpa-btn-danger"
            >
              Thu hồi ngay &amp; Xóa cache Redis (≤ 300s)
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
