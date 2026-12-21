/**
 * Unified Lucide icon wrappers compatible with Astryx <Icon icon={...} />,
 * <IconButton icon={...} />, <SideNavItem icon={...} />, and direct JSX usage.
 * All icons enforce strokeWidth={1.75} and aria-hidden="true".
 */
import type { SVGProps } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BookOpen,
  Calendar,
  CheckCircle2,
  ChevronRight,
  Clock,
  Command,
  Copy,
  Database,
  ExternalLink,
  FileText,
  Flag,
  GitBranch,
  History,
  Layers,
  Lock,
  LogOut,
  Moon,
  Plus,
  RefreshCw,
  Search,
  Send,
  Shield,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  SquarePen,
  Sun,
  User,
  X,
  type LucideIcon,
} from "lucide-react";

type IconSvgProps = SVGProps<SVGSVGElement>;

function wrapLucide(IconComponent: LucideIcon, displayName: string) {
  function CkpaIcon({ strokeWidth = 1.75, ...rest }: IconSvgProps) {
    return (
      <IconComponent
        aria-hidden="true"
        strokeWidth={typeof strokeWidth === "number" ? strokeWidth : Number(strokeWidth) || 1.75}
        {...(rest as Omit<IconSvgProps, "ref">)}
      />
    );
  }
  CkpaIcon.displayName = displayName;
  return CkpaIcon;
}

// Existing exports (preserved)
export const RefreshIcon = wrapLucide(RefreshCw, "RefreshIcon");
export const FlagIcon = wrapLucide(Flag, "FlagIcon");
export const SendIcon = wrapLucide(Send, "SendIcon");
export const PlusIcon = wrapLucide(Plus, "PlusIcon");
export const LogoutIcon = wrapLucide(LogOut, "LogoutIcon");
export const ShieldIcon = wrapLucide(Shield, "ShieldIcon");
export const EditIcon = wrapLucide(SquarePen, "EditIcon");
export const UserIcon = wrapLucide(User, "UserIcon");
export const BookIcon = wrapLucide(BookOpen, "BookIcon");

// Extended SongNhat CKPA UI icons
export const SearchIcon = wrapLucide(Search, "SearchIcon");
export const SunIcon = wrapLucide(Sun, "SunIcon");
export const MoonIcon = wrapLucide(Moon, "MoonIcon");
export const CommandIcon = wrapLucide(Command, "CommandIcon");
export const SlidersIcon = wrapLucide(SlidersHorizontal, "SlidersIcon");
export const AlertTriangleIcon = wrapLucide(AlertTriangle, "AlertTriangleIcon");
export const CheckCircleIcon = wrapLucide(CheckCircle2, "CheckCircleIcon");
export const LockIcon = wrapLucide(Lock, "LockIcon");
export const FileTextIcon = wrapLucide(FileText, "FileTextIcon");
export const ExternalLinkIcon = wrapLucide(ExternalLink, "ExternalLinkIcon");
export const CopyIcon = wrapLucide(Copy, "CopyIcon");
export const CalendarIcon = wrapLucide(Calendar, "CalendarIcon");
export const ClockIcon = wrapLucide(Clock, "ClockIcon");
export const ArrowRightIcon = wrapLucide(ArrowRight, "ArrowRightIcon");
export const SparklesIcon = wrapLucide(Sparkles, "SparklesIcon");
export const DatabaseIcon = wrapLucide(Database, "DatabaseIcon");
export const ActivityIcon = wrapLucide(Activity, "ActivityIcon");
export const XIcon = wrapLucide(X, "XIcon");
export const ChevronRightIcon = wrapLucide(ChevronRight, "ChevronRightIcon");
export const LayersIcon = wrapLucide(Layers, "LayersIcon");
export const ShieldAlertIcon = wrapLucide(ShieldAlert, "ShieldAlertIcon");
export const HistoryIcon = wrapLucide(History, "HistoryIcon");
export const GitBranchIcon = wrapLucide(GitBranch, "GitBranchIcon");
