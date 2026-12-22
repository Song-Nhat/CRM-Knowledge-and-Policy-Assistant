"use client";

import { motion } from "motion/react";
import { useRouter } from "next/navigation";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentType,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type SVGProps,
  type SyntheticEvent,
} from "react";

import { SPRING_SNAPPY } from "../lib/motion";
import { useThemeMode } from "./AstryxProviders";
import {
  ActivityIcon,
  ArrowRightIcon,
  BookIcon,
  ClockIcon,
  DatabaseIcon,
  FileTextIcon,
  LayersIcon,
  LockIcon,
  MoonIcon,
  PlusIcon,
  SearchIcon,
  ShieldIcon,
  SlidersIcon,
  SunIcon,
  UserIcon,
  XIcon,
} from "./icons";

export interface CommandPaletteProps {
  isOpen: boolean;
  onClose: () => void;
  roles: string[];
}

interface CommandItem {
  id: string;
  group: string;
  title: string;
  description: string;
  keywords: string;
  icon: ComponentType<SVGProps<SVGSVGElement>>;
  run: () => void;
}

const ADMIN_ROLES = new Set([
  "administrator",
  "steward",
  "policy_owner",
  "privacy_security_owner",
]);
const EVALUATION_ROLES = new Set(["independent_evaluator", "administrator"]);
const USER_GOV_ROLES = new Set(["administrator", "privacy_security_owner"]);

function stripDiacritics(input: string): string {
  return input
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "D")
    .toLowerCase();
}

export function CommandPalette({ isOpen, onClose, roles }: CommandPaletteProps) {
  const router = useRouter();
  const { mode, toggleMode } = useThemeMode();
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  const canAccessAdmin = roles.some((r) => ADMIN_ROLES.has(r));
  const canAccessEvaluation = roles.some((r) => EVALUATION_ROLES.has(r));
  const canAccessUsers = roles.some((r) => USER_GOV_ROLES.has(r));

  const commands = useMemo<CommandItem[]>(() => {
    const go = (href: string) => {
      onClose();
      router.push(href);
    };

    const items: CommandItem[] = [
      {
        id: "nav-chat",
        group: "Điều hướng",
        title: "Tra cứu AI",
        description: "Đặt câu hỏi chính sách và xem gói trả lời 7 phần xác thực",
        keywords: "chat tra cuu ai chinh sach cau hoi",
        icon: SearchIcon,
        run: () => go("/chat"),
      },
      {
        id: "nav-evidence",
        group: "Điều hướng",
        title: "Kho nguồn & Phiên bản",
        description: "Tra cứu đoạn văn bản gốc, trạng thái vòng đời và dòng phiên bản",
        keywords: "evidence kho nguon tai lieu phien ban lifecycle",
        icon: BookIcon,
        run: () => go("/evidence"),
      },
      {
        id: "nav-referrals",
        group: "Điều hướng",
        title: "Chuyển xử lý & Phản hồi",
        description: "Quản lý phiếu leo thang Annex B và hàng đợi phản hồi KNW 07",
        keywords: "referral chuyen xu ly phan hoi feedback annex",
        icon: ClockIcon,
        run: () => go("/referrals"),
      },
    ];

    if (canAccessEvaluation) {
      items.push({
        id: "nav-evaluation",
        group: "Điều hướng",
        title: "Đánh giá độc lập (Chinese Wall)",
        description: "Kiểm định phân vùng Dev / Val / Sealed 100 / Challenge",
        keywords: "evaluation danh gia doc lap chinese wall s4 sealed",
        icon: ShieldIcon,
        run: () => go("/evaluation"),
      });
    }

    if (canAccessAdmin) {
      items.push({
        id: "nav-admin",
        group: "Điều hướng",
        title: "Quản trị vận hành",
        description: "Vòng đời, nhập liệu CSV, kiểm toán, chi phí và chẩn đoán",
        keywords: "admin quan tri van hanh csv audit",
        icon: SlidersIcon,
        run: () => go("/admin"),
      });
    }

    if (canAccessUsers) {
      items.push({
        id: "nav-admin-users",
        group: "Điều hướng",
        title: "Tài khoản & Phân quyền RBAC",
        description: "Quản lý danh bạ nội bộ và hạn mức người dùng Pilot",
        keywords: "users tai khoan phan quyen rbac iam",
        icon: UserIcon,
        run: () => go("/admin/users"),
      });
    }

    // 3 SongNhat policy groups
    items.push(
      {
        id: "policy-commercial",
        group: "Nhóm chính sách SongNhat",
        title: "Báo giá & phê duyệt thương mại",
        description: "Tra cứu ngưỡng chiết khấu, thẩm quyền duyệt và điều kiện ngoại lệ B2B",
        keywords: "bao gia chiet khau phe duyet thuong mai b2b commercial quoting",
        icon: LayersIcon,
        run: () =>
          go(`/chat?q=${encodeURIComponent("Quy định báo giá và phê duyệt thương mại B2B")}`),
      },
      {
        id: "policy-customer-info",
        group: "Nhóm chính sách SongNhat",
        title: "Xử lý thông tin khách hàng",
        description: "Quy chuẩn bảo mật dữ liệu, ẩn PII và phân quyền truy cập CRM",
        keywords: "thong tin khach hang bao mat pii du lieu customer info handling",
        icon: LockIcon,
        run: () =>
          go(`/chat?q=${encodeURIComponent("Quy định xử lý và bảo mật thông tin khách hàng")}`),
      },
      {
        id: "policy-service-warranty",
        group: "Nhóm chính sách SongNhat",
        title: "Điều phối dịch vụ & bảo hành",
        description: "Quy trình tiếp nhận yêu cầu kỹ thuật, SLA và điều kiện bảo hành",
        keywords: "dieu phoi dich vu bao hanh sla ky thuat service warranty routing",
        icon: FileTextIcon,
        run: () =>
          go(`/chat?q=${encodeURIComponent("Quy trình điều phối dịch vụ và bảo hành")}`),
      }
    );

    // Quick actions
    items.push({
      id: "action-create-referral",
      group: "Thao tác nhanh",
      title: "Tạo phiếu chuyển xử lý mới",
      description: "Mở ngay biểu mẫu chuyển tuyến / leo thang ngoại lệ",
      keywords: "tao phieu moi referral create new escalation",
      icon: PlusIcon,
      run: () => go("/referrals?action=create"),
    });

    if (canAccessAdmin) {
      items.push(
        {
          id: "admin-lifecycle",
          group: "Quản trị nhanh",
          title: "Quản trị · Vận hành & Vòng đời",
          description: "Rút hồi khẩn cấp và kiểm tra SLA làm mới",
          keywords: "admin lifecycle vong doi rut hoi ops05",
          icon: ActivityIcon,
          run: () => go("/admin?tab=lifecycle"),
        },
        {
          id: "admin-ingestion",
          group: "Quản trị nhanh",
          title: "Quản trị · Nhập liệu CSV",
          description: "Kiểm tra lô CSV và hàng đợi cách ly quarantine",
          keywords: "admin ingestion nhap lieu csv quarantine",
          icon: DatabaseIcon,
          run: () => go("/admin?tab=ingestion"),
        },
        {
          id: "admin-security",
          group: "Quản trị nhanh",
          title: "Quản trị · Bảo mật & Kiểm toán",
          description: "Trạng thái cách ly IAM và nhật ký hành động",
          keywords: "admin security audit bao mat kiem toan",
          icon: ShieldIcon,
          run: () => go("/admin?tab=audit"),
        },
        {
          id: "admin-cost",
          group: "Quản trị nhanh",
          title: "Quản trị · Chi phí & Bàn giao",
          description: "Theo dõi hạn mức gói trả lời và xuất dữ liệu bàn giao",
          keywords: "admin cost chi phi ban giao export",
          icon: FileTextIcon,
          run: () => go("/admin?tab=cost"),
        },
        {
          id: "admin-diagnostics",
          group: "Quản trị nhanh",
          title: "Quản trị · Hệ thống & Chẩn đoán",
          description: "Trạng thái /health, /ready và phụ thuộc dịch vụ",
          keywords: "admin diagnostics he thong chan doan health ready",
          icon: ActivityIcon,
          run: () => go("/admin?tab=diagnostics"),
        }
      );
    }

    items.push({
      id: "action-toggle-theme",
      group: "Giao diện",
      title: mode === "light" ? "Chuyển sang giao diện tối (Deep Graphite)" : "Chuyển sang giao diện sáng (Light Precision)",
      description: "Lưu lựa chọn giao diện trên trình duyệt hiện tại",
      keywords: "theme giao dien sang toi dark light mode",
      icon: mode === "light" ? MoonIcon : SunIcon,
      run: () => {
        toggleMode();
        onClose();
      },
    });

    return items;
  }, [canAccessAdmin, canAccessEvaluation, canAccessUsers, mode, onClose, router, toggleMode]);

  const filtered = useMemo(() => {
    const normalized = stripDiacritics(query.trim());
    if (!normalized) return commands;
    return commands.filter((item) => {
      const hay = stripDiacritics(`${item.title} ${item.description} ${item.group} ${item.keywords}`);
      return hay.includes(normalized);
    });
  }, [commands, query]);

  const grouped = useMemo(() => {
    const map = new Map<string, Array<{ item: CommandItem; flatIndex: number }>>();
    filtered.forEach((item, flatIndex) => {
      const list = map.get(item.group) ?? [];
      list.push({ item, flatIndex });
      map.set(item.group, list);
    });
    return Array.from(map.entries());
  }, [filtered]);

  // Open native top-layer <dialog> via showModal() so Ctrl+K stacks above any open Drawer/Dialog
  useEffect(() => {
    if (!isOpen) return;
    const dialog = dialogRef.current;
    if (!dialog) return;

    previousFocusRef.current = document.activeElement as HTMLElement | null;
    setQuery("");
    setActiveIndex(0);

    if (!dialog.open && typeof dialog.showModal === "function") {
      dialog.showModal();
    }
    inputRef.current?.focus();

    return () => {
      if (dialog.open && typeof dialog.close === "function") {
        dialog.close();
      }
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && prev.isConnected && typeof prev.focus === "function") {
        prev.focus();
      }
    };
  }, [isOpen]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  useEffect(() => {
    if (!isOpen) return;
    itemRefs.current[activeIndex]?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, isOpen]);

  function handleCancel(event: SyntheticEvent<HTMLDialogElement>) {
    event.preventDefault();
    event.stopPropagation();
    onClose();
  }

  function handleBackdropClick(event: ReactMouseEvent<HTMLDialogElement>) {
    if (event.target === event.currentTarget) {
      onClose();
    }
  }

  function handleKeyDown(event: ReactKeyboardEvent<HTMLDialogElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      event.nativeEvent.stopImmediatePropagation();
      onClose();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev + 1) % filtered.length);
      }
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev - 1 + filtered.length) % filtered.length);
      }
      return;
    }
    if (event.key === "Enter" && filtered[activeIndex]) {
      event.preventDefault();
      filtered[activeIndex].run();
      return;
    }
    if (event.key === "Tab" && dialogRef.current) {
      const focusable = Array.from(
        dialogRef.current.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  }

  if (!isOpen) {
    return null;
  }

  return (
    <dialog
      ref={dialogRef}
      aria-label="Bảng lệnh nhanh SongNhat CKPA"
      data-testid="command-palette-dialog"
      className="ckpa-cmdk-native-dialog"
      onCancel={handleCancel}
      onClick={handleBackdropClick}
      onKeyDown={handleKeyDown}
    >
      <motion.div
        className="ckpa-cmdk-dialog"
        initial={{ opacity: 0, scale: 0.96, y: -8 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={SPRING_SNAPPY}
      >
            <div className="ckpa-cmdk-input-row">
              <SearchIcon width={17} height={17} />
              <input
                ref={inputRef}
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Tìm trang, nhóm chính sách hoặc thao tác nhanh..."
                aria-label="Tìm kiếm lệnh nhanh"
                className="ckpa-cmdk-input"
                data-testid="command-palette-input"
              />
              <button
                type="button"
                className="ckpa-cmdk-close"
                aria-label="Đóng bảng lệnh nhanh"
                onClick={onClose}
              >
                <XIcon width={16} height={16} />
              </button>
            </div>

            <div className="ckpa-cmdk-list" role="listbox" aria-label="Danh sách lệnh">
              {grouped.length === 0 ? (
                <div className="ckpa-cmdk-empty">
                  Không tìm thấy lệnh phù hợp với &ldquo;{query.trim()}&rdquo;.
                </div>
              ) : (
                grouped.map(([groupLabel, entries]) => (
                  <div key={groupLabel} className="ckpa-cmdk-group" role="group" aria-label={groupLabel}>
                    <div className="ckpa-cmdk-group-label">{groupLabel}</div>
                    {entries.map(({ item, flatIndex }) => {
                      const ItemIcon = item.icon;
                      const isActive = flatIndex === activeIndex;
                      return (
                        <button
                          key={item.id}
                          ref={(el) => {
                            itemRefs.current[flatIndex] = el;
                          }}
                          type="button"
                          role="option"
                          aria-selected={isActive}
                          data-active={isActive ? "true" : "false"}
                          data-testid={`command-item-${item.id}`}
                          className="ckpa-cmdk-item"
                          onMouseEnter={() => setActiveIndex(flatIndex)}
                          onClick={item.run}
                        >
                          <span className="ckpa-cmdk-item-main">
                            <span className="ckpa-cmdk-item-icon" aria-hidden="true">
                              <ItemIcon width={15} height={15} />
                            </span>
                            <span className="ckpa-cmdk-item-text">
                              <span className="ckpa-cmdk-item-title">{item.title}</span>
                              <span className="ckpa-cmdk-item-desc">{item.description}</span>
                            </span>
                          </span>
                          <ArrowRightIcon width={14} height={14} aria-hidden="true" />
                        </button>
                      );
                    })}
                  </div>
                ))
              )}
            </div>

            <div className="ckpa-cmdk-footer">
              <div className="ckpa-cmdk-hints">
                <span>
                  <kbd className="ckpa-kbd">↑</kbd> <kbd className="ckpa-kbd">↓</kbd> di chuyển
                </span>
                <span>
                  <kbd className="ckpa-kbd">Enter</kbd> mở
                </span>
                <span>
                  <kbd className="ckpa-kbd">Esc</kbd> đóng
                </span>
              </div>
              <span className="ckpa-mono">SongNhat CKPA</span>
            </div>
      </motion.div>
    </dialog>
  );
}

export default CommandPalette;
