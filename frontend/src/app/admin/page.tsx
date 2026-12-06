"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import {
  exportOpenHandover,
  formatApiError,
  getAdminOpsSummary,
  getEmergencyDisableState,
  getMonthlyCostMeter,
  getStoredUserProfile,
  importCsvBatch,
  listChangeImpacts,
  listQuarantineItems,
  setEmergencyDisable,
  subscribeAuthChange,
  transitionPolicyLifecycle,
  withdrawPolicyImmediately,
} from "../../lib/api";
import type { UserProfile } from "../../lib/api";
import type {
  AdminOpsSummary,
  ChangeImpactReportItem,
  CostMeterSummary,
  CsvValidationReport,
  EmergencyDisableState,
  OpenExportBundle,
  PolicyLifecycleStatus,
  QuarantineItem,
} from "../../types/answer";

const ADMIN_ALLOWED_ROLES = new Set(["administrator", "steward", "policy_owner"]);

const LIFECYCLE_STATUS_OPTIONS: { value: PolicyLifecycleStatus; label: string }[] = [
  { value: "draft", label: "Bản nháp (draft)" },
  { value: "owner_reviewed", label: "Chủ sở hữu đã rà soát (owner_reviewed)" },
  { value: "approved", label: "Đã phê duyệt (approved)" },
  { value: "effective", label: "Đang hiệu lực (effective)" },
  { value: "scheduled", label: "Đã lên lịch (scheduled)" },
  { value: "superseded", label: "Đã thay thế (superseded)" },
  { value: "withdrawn", label: "Đã thu hồi (withdrawn)" },
];

function calcPercent(used: number, quota: number): number {
  if (quota <= 0) return 0;
  return Math.min(100, Math.round((used / quota) * 100));
}

export default function AdminConsolePage() {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [authReady, setAuthReady] = useState(false);

  const [summary, setSummary] = useState<AdminOpsSummary | null>(null);
  const [costMeter, setCostMeter] = useState<CostMeterSummary | null>(null);
  const [quarantine, setQuarantine] = useState<QuarantineItem[]>([]);
  const [importReport, setImportReport] = useState<CsvValidationReport | null>(null);
  const [handoverBundle, setHandoverBundle] = useState<OpenExportBundle | null>(null);

  const [sourceType, setSourceType] = useState<"passages" | "critical_fields">("passages");
  const [batchType, setBatchType] = useState<"full_snapshot" | "delta">("full_snapshot");
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [manifestFile, setManifestFile] = useState<File | null>(null);

  const [lifecycleVersionId, setLifecycleVersionId] = useState("");
  const [lifecycleTargetStatus, setLifecycleTargetStatus] =
    useState<PolicyLifecycleStatus>("owner_reviewed");
  const [lifecycleReason, setLifecycleReason] = useState("");

  const [emergencyState, setEmergencyState] = useState<EmergencyDisableState | null>(null);
  const [emergencyReason, setEmergencyReason] = useState("");

  const [changeImpacts, setChangeImpacts] = useState<ChangeImpactReportItem[]>([]);
  const [changeImpactsLoaded, setChangeImpactsLoaded] = useState(false);

  const [withdrawVersionId, setWithdrawVersionId] = useState("");
  const [withdrawReason, setWithdrawReason] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const syncProfile = () => {
      setProfile(getStoredUserProfile());
      setAuthReady(true);
    };
    syncProfile();
    return subscribeAuthChange(syncProfile);
  }, []);

  const hasAdminAccess = Boolean(
    profile?.roles.some((role) => ADMIN_ALLOWED_ROLES.has(role))
  );
  const canManagePolicies = Boolean(
    profile?.roles.some((r) => r === "administrator" || r === "policy_owner")
  );

  useEffect(() => {
    if (!canManagePolicies) return;
    let active = true;
    void getEmergencyDisableState()
      .then((state) => {
        if (active) setEmergencyState(state);
      })
      .catch(() => {
        // Keep panel usable even if initial status check fails
      });
    return () => {
      active = false;
    };
  }, [canManagePolicies]);

  async function loadSummary() {
    setError(null);
    setNotice(null);
    try {
      const data = await getAdminOpsSummary();
      setSummary(data);
    } catch (err) {
      setError(formatApiError(err, "Không thể tải cấu hình vận hành."));
    }
  }

  async function loadCostMeter() {
    setError(null);
    setNotice(null);
    try {
      const data = await getMonthlyCostMeter();
      setCostMeter(data);
    } catch (err) {
      setError(formatApiError(err, "Không thể tải thông tin định mức & chi phí."));
    }
  }

  async function loadQuarantine(clearNotice = true) {
    setError(null);
    if (clearNotice) {
      setNotice(null);
    }
    try {
      const items = await listQuarantineItems();
      setQuarantine(items);
    } catch (err) {
      setError(formatApiError(err, "Không thể tải danh sách cách ly."));
    }
  }

  async function handleCsvImport() {
    setError(null);
    setNotice(null);
    if (!csvFile || !manifestFile || !idempotencyKey.trim()) {
      setError("Vui lòng chọn tệp CSV, tệp đối chiếu nguồn (Manifest CSV) và nhập mã chống trùng lặp.");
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
      const sourceLabel =
        report.source_type === "passages" ? "Trích đoạn tài liệu" : "Trường dữ liệu quan trọng";
      const batchLabel =
        report.batch_type === "full_snapshot" ? "Toàn bộ (Snapshot)" : "Cập nhật bổ sung (Delta)";
      setNotice(
        `Đã nhập ${sourceLabel} · ${batchLabel}: chấp nhận ${report.accepted_rows}/${report.received_rows} dòng, cách ly ${report.quarantined_rows} dòng.`
      );
      await loadQuarantine(false);
    } catch (err) {
      setError(formatApiError(err, "Không thể nhập dữ liệu CSV."));
    }
  }

  async function handleExportHandover() {
    setError(null);
    setNotice(null);
    try {
      const bundle = await exportOpenHandover();
      setHandoverBundle(bundle);
      setNotice("Đã xuất gói dữ liệu bàn giao thành công.");
    } catch (err) {
      setError(formatApiError(err, "Không thể xuất dữ liệu bàn giao."));
    }
  }

  async function handleLifecycleTransition() {
    setError(null);
    setNotice(null);
    const versionId = lifecycleVersionId.trim();
    const reason = lifecycleReason.trim();
    if (!versionId) {
      setError("Vui lòng nhập Mã phiên bản chính sách cần chuyển trạng thái.");
      return;
    }
    if (reason.length < 3) {
      setError("Lý do chuyển trạng thái phải có ít nhất 3 ký tự.");
      return;
    }
    try {
      const res = await transitionPolicyLifecycle(versionId, {
        target_status: lifecycleTargetStatus,
        reason,
      });
      setLifecycleVersionId("");
      setLifecycleReason("");
      setNotice(
        `Đã chuyển phiên bản ${res.policy_version_id} từ ${res.previous_status} sang ${res.current_status}.`
      );
    } catch (err) {
      setError(formatApiError(err, "Không thể chuyển trạng thái vòng đời chính sách."));
    }
  }

  async function loadEmergencyState() {
    setError(null);
    setNotice(null);
    try {
      const state = await getEmergencyDisableState();
      setEmergencyState(state);
    } catch (err) {
      setError(formatApiError(err, "Không thể kiểm tra trạng thái tạm khóa khẩn cấp."));
    }
  }

  async function handleToggleEmergencyDisable() {
    setError(null);
    setNotice(null);
    const reason = emergencyReason.trim();
    if (reason.length < 5) {
      setError("Lý do thay đổi chế độ tạm khóa phải có ít nhất 5 ký tự.");
      return;
    }
    const nextDisabled = !(emergencyState?.disabled ?? false);
    try {
      const updated = await setEmergencyDisable({
        disabled: nextDisabled,
        reason,
      });
      setEmergencyState(updated);
      setEmergencyReason("");
      setNotice(
        updated.disabled
          ? "Đã bật chế độ tạm khóa khẩn cấp (chuyển sang tra cứu thủ công & chuyển xử lý)."
          : "Đã tắt chế độ tạm khóa khẩn cấp, hệ thống hoạt động bình thường."
      );
    } catch (err) {
      setError(formatApiError(err, "Không thể cập nhật chế độ tạm khóa khẩn cấp."));
    }
  }

  async function loadChangeImpacts() {
    setError(null);
    setNotice(null);
    try {
      const items = await listChangeImpacts();
      setChangeImpacts(items);
      setChangeImpactsLoaded(true);
    } catch (err) {
      setError(formatApiError(err, "Không thể tải báo cáo tác động thay đổi."));
    }
  }

  async function handleInstantWithdraw() {
    setError(null);
    setNotice(null);
    const versionId = withdrawVersionId.trim();
    const reason = withdrawReason.trim();
    if (!versionId) {
      setError("Vui lòng nhập Mã phiên bản chính sách cần thu hồi.");
      return;
    }
    if (reason.length < 5) {
      setError("Lý do thu hồi phải có ít nhất 5 ký tự.");
      return;
    }
    try {
      const result = await withdrawPolicyImmediately(versionId, reason);
      setWithdrawVersionId("");
      setWithdrawReason("");
      setNotice(
        `Đã thu hồi ngay phiên bản ${versionId} (đánh dấu hết hiệu lực ${result.stale_answers_marked} câu trả lời liên quan).`
      );
    } catch (err) {
      setError(formatApiError(err, "Không thể thu hồi chính sách."));
    }
  }

  if (!authReady) {
    return (
      <div className="ckpa-card" style={{ color: "var(--text-muted)" }}>
        Đang kiểm tra quyền truy cập…
      </div>
    );
  }

  if (!hasAdminAccess) {
    return (
      <section
        role="alert"
        className="ckpa-card"
        style={{
          display: "grid",
          gap: 12,
          padding: 24,
          backgroundColor: "var(--danger-bg)",
          borderColor: "var(--danger-border)",
          color: "var(--danger-fg)",
        }}
      >
        <h2 style={{ margin: 0, fontSize: 16, fontWeight: 600 }}>Không có quyền truy cập</h2>
        <p style={{ margin: 0, fontSize: 13.5, lineHeight: 1.6 }}>
          Trang này chỉ dành cho Quản trị viên, Steward hoặc Chủ sở hữu chính sách.
        </p>
        <div>
          <Link href="/chat" className="ckpa-btn ckpa-btn-primary">
            Quay lại Tra cứu
          </Link>
        </div>
      </section>
    );
  }

  return (
    <div style={{ display: "grid", gap: 16 }}>
      {error && (
        <div
          role="alert"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--danger-bg)",
            borderColor: "var(--danger-border)",
            color: "var(--danger-fg)",
            padding: "10px 14px",
            fontSize: 13,
          }}
        >
          {error}
        </div>
      )}

      {notice && (
        <div
          role="status"
          className="ckpa-card"
          style={{
            backgroundColor: "var(--ok-bg)",
            borderColor: "var(--ok-border)",
            color: "var(--ok-fg)",
            padding: "10px 14px",
            fontSize: 13,
          }}
        >
          {notice}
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
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>Cấu hình vận hành</h2>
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
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Múi giờ &amp; Chế độ trả lời
              </div>
              <div style={{ fontWeight: 600, fontSize: 14, marginTop: 4 }}>{summary.timezone}</div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                Phát luồng trực tiếp: {summary.answer_streaming_enabled ? "Bật" : "Tắt (kiểm duyệt trước)"}
              </div>
            </div>

            <div className="ckpa-card" style={{ background: "var(--bg-canvas)", padding: 12 }}>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Giới hạn kho tài liệu</div>
              <div className="mono" style={{ fontWeight: 600, fontSize: 14, marginTop: 4 }}>
                {summary.corpus_max_documents} tài liệu · {summary.corpus_max_passages} đoạn
              </div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                {summary.corpus_max_critical_fields} trường dữ liệu quan trọng
              </div>
            </div>

            <div className="ckpa-card" style={{ background: "var(--bg-canvas)", padding: 12 }}>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Giới hạn vận hành</div>
              <div className="mono" style={{ fontWeight: 600, fontSize: 14, marginTop: 4 }}>
                {summary.pilot_max_named_users} người dùng
              </div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                {summary.pilot_max_concurrent_sessions} phiên đồng thời
              </div>
            </div>

            <div className="ckpa-card" style={{ background: "var(--bg-canvas)", padding: 12 }}>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Ngưỡng cảnh báo dữ liệu cũ
              </div>
              <div className="mono" style={{ fontWeight: 600, fontSize: 14, marginTop: 4 }}>
                &gt; {summary.snapshot_staleness_threshold_hours} giờ
              </div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                Hiển thị nhắc cập nhật
              </div>
            </div>
          </div>
        )}
      </section>

      {canManagePolicies && (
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
            <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>Định mức &amp; Chi phí</h2>
            <button type="button" onClick={loadCostMeter} className="ckpa-btn ckpa-btn-secondary">
              Tải định mức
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
                  <span>Lượt gọi mô hình AI</span>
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
                  Token đầu vào: {costMeter.total_input_tokens.toLocaleString()}
                </span>
                <span className="ckpa-chip mono">
                  Token đầu ra: {costMeter.total_output_tokens.toLocaleString()}
                </span>
                <span className="ckpa-chip mono">Tạm giữ: {costMeter.hold_count}</span>
                <span className="ckpa-chip mono">Lỗi: {costMeter.error_count}</span>
              </div>
            </div>
          )}
        </section>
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
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>
            Nhập dữ liệu CSV &amp; Hàng đợi cách ly
          </h2>
          <button type="button" onClick={() => void loadQuarantine()} className="ckpa-btn ckpa-btn-secondary">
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
            aria-label="Loại dữ liệu CSV"
            value={sourceType}
            onChange={(e) => setSourceType(e.target.value as "passages" | "critical_fields")}
          >
            <option value="passages">Trích đoạn tài liệu</option>
            <option value="critical_fields">Trường dữ liệu quan trọng</option>
          </select>

          <select
            className="ckpa-input"
            aria-label="Chế độ nhập dữ liệu"
            value={batchType}
            onChange={(e) => setBatchType(e.target.value as "full_snapshot" | "delta")}
          >
            <option value="full_snapshot">Toàn bộ (Snapshot)</option>
            <option value="delta">Cập nhật bổ sung (Delta)</option>
          </select>

          <input
            type="text"
            className="ckpa-input"
            aria-label="Mã chống trùng lặp"
            placeholder="Mã chống trùng lặp (VD: BATCH-2026-12-01)"
            value={idempotencyKey}
            onChange={(e) => setIdempotencyKey(e.target.value)}
          />
        </div>

        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
          <label style={{ fontSize: 12.5, display: "grid", gap: 4 }}>
            <span>Tệp dữ liệu CSV</span>
            <input
              type="file"
              accept=".csv"
              onChange={(e) => setCsvFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <label style={{ fontSize: 12.5, display: "grid", gap: 4 }}>
            <span>Tệp đối chiếu nguồn (Manifest CSV)</span>
            <input
              type="file"
              accept=".csv"
              onChange={(e) => setManifestFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <button type="button" onClick={handleCsvImport} className="ckpa-btn ckpa-btn-primary">
            Nhập dữ liệu CSV
          </button>
        </div>

        {importReport && (
          <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }} className="mono">
            Lô {importReport.batch_id ?? "—"} · Chấp nhận: {importReport.accepted_rows} · Từ chối:{" "}
            {importReport.rejected_rows} · Cách ly: {importReport.quarantined_rows}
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
                    Lô {item.batch_id} · Dòng #{item.row_number}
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
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>Xuất dữ liệu bàn giao</h2>
          <button
            type="button"
            onClick={handleExportHandover}
            className="ckpa-btn ckpa-btn-secondary"
          >
            Xuất dữ liệu bàn giao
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

      {canManagePolicies && (
        <section className="ckpa-card" style={{ display: "grid", gap: 12 }}>
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>Chuyển trạng thái vòng đời</h2>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
              gap: 10,
            }}
          >
            <input
              type="text"
              className="ckpa-input"
              aria-label="Mã phiên bản chuyển trạng thái"
              placeholder="Mã phiên bản chính sách (VD: PVER-001)"
              value={lifecycleVersionId}
              onChange={(e) => setLifecycleVersionId(e.target.value)}
            />
            <select
              className="ckpa-input"
              aria-label="Trạng thái đích"
              value={lifecycleTargetStatus}
              onChange={(e) => setLifecycleTargetStatus(e.target.value as PolicyLifecycleStatus)}
            >
              {LIFECYCLE_STATUS_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
            <input
              type="text"
              className="ckpa-input"
              aria-label="Lý do chuyển trạng thái"
              placeholder="Lý do chuyển trạng thái (tối thiểu 3 ký tự)..."
              value={lifecycleReason}
              onChange={(e) => setLifecycleReason(e.target.value)}
            />
          </div>
          <div>
            <button
              type="button"
              onClick={handleLifecycleTransition}
              className="ckpa-btn ckpa-btn-primary"
            >
              Chuyển trạng thái
            </button>
          </div>
        </section>
      )}

      {canManagePolicies && (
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
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>Chế độ tạm khóa khẩn cấp</h2>
              <span
                className="ckpa-pill"
                style={{
                  backgroundColor: emergencyState?.disabled ? "var(--danger-bg)" : "var(--ok-bg)",
                  color: emergencyState?.disabled ? "var(--danger-fg)" : "var(--ok-fg)",
                }}
              >
                {emergencyState
                  ? emergencyState.disabled
                    ? "Đang tạm khóa"
                    : "Đang hoạt động"
                  : "Chưa tải trạng thái"}
              </span>
            </div>
            <button
              type="button"
              onClick={loadEmergencyState}
              className="ckpa-btn ckpa-btn-secondary"
            >
              Kiểm tra trạng thái
            </button>
          </div>

          {emergencyState?.reason && (
            <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
              Lý do gần nhất: {emergencyState.reason}
            </div>
          )}

          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
            <input
              type="text"
              className="ckpa-input"
              aria-label="Lý do tạm khóa khẩn cấp"
              placeholder="Lý do bật/tắt tạm khóa (tối thiểu 5 ký tự)..."
              value={emergencyReason}
              onChange={(e) => setEmergencyReason(e.target.value)}
              style={{ flex: "1 1 280px" }}
            />
            <button
              type="button"
              onClick={handleToggleEmergencyDisable}
              className={
                emergencyState?.disabled ? "ckpa-btn ckpa-btn-primary" : "ckpa-btn ckpa-btn-danger"
              }
            >
              {emergencyState?.disabled ? "Tắt tạm khóa" : "Bật tạm khóa"}
            </button>
          </div>
        </section>
      )}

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
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>Báo cáo tác động thay đổi</h2>
          <button
            type="button"
            onClick={loadChangeImpacts}
            className="ckpa-btn ckpa-btn-secondary"
          >
            Tải báo cáo tác động
          </button>
        </div>

        {changeImpactsLoaded && changeImpacts.length === 0 && (
          <div style={{ fontSize: 13, color: "var(--text-muted)" }}>
            Chưa có bản ghi tác động thay đổi nào.
          </div>
        )}

        {changeImpacts.length > 0 && (
          <div style={{ overflowX: "auto" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12.5 }}>
              <thead>
                <tr style={{ textAlign: "left", borderBottom: "1px solid var(--border-subtle)" }}>
                  <th style={{ padding: "6px 8px" }}>Sự kiện</th>
                  <th style={{ padding: "6px 8px" }}>Phiên bản</th>
                  <th style={{ padding: "6px 8px" }}>Câu trả lời hết hiệu lực</th>
                  <th style={{ padding: "6px 8px" }}>Người thực hiện</th>
                  <th style={{ padding: "6px 8px" }}>Lý do</th>
                  <th style={{ padding: "6px 8px" }}>Thời điểm</th>
                </tr>
              </thead>
              <tbody>
                {changeImpacts.map((item) => (
                  <tr
                    key={item.id}
                    style={{ borderBottom: "1px solid var(--border-subtle)" }}
                  >
                    <td style={{ padding: "6px 8px" }} className="mono">
                      {item.event_type}
                    </td>
                    <td style={{ padding: "6px 8px" }} className="mono">
                      {item.policy_version_id ?? "—"}
                    </td>
                    <td style={{ padding: "6px 8px" }} className="mono">
                      {item.stale_answers_marked}
                    </td>
                    <td style={{ padding: "6px 8px" }} className="mono">
                      {item.actor_id ?? "—"}
                    </td>
                    <td style={{ padding: "6px 8px" }}>{item.reason}</td>
                    <td style={{ padding: "6px 8px" }} className="mono">
                      {item.created_at}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {canManagePolicies && (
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
              Thu hồi khẩn cấp
            </h2>
            <span
              className="ckpa-pill"
              style={{ backgroundColor: "#fff", color: "var(--danger-fg)" }}
            >
              Cam kết ≤ 5 phút
            </span>
          </div>

          <div style={{ display: "grid", gap: 10, maxWidth: 520 }}>
            <input
              type="text"
              className="ckpa-input"
              aria-label="Mã phiên bản chính sách"
              placeholder="Mã phiên bản chính sách (VD: PVER-001)"
              value={withdrawVersionId}
              onChange={(e) => setWithdrawVersionId(e.target.value)}
              style={{ backgroundColor: "#fff" }}
            />
            <input
              type="text"
              className="ckpa-input"
              aria-label="Lý do thu hồi bắt buộc"
              placeholder="Lý do thu hồi bắt buộc (tối thiểu 5 ký tự)..."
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
                Thu hồi ngay &amp; Xóa bộ nhớ đệm
              </button>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
