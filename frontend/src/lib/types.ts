export interface UserProfile {
  id: string;
  name: string;
  username: string;
  email: string;
  avatar: string;
  discordId?: string;
  role: string;
  sseRoles?: string[];
  isAdmin: boolean;
}

export interface QuotaStatus {
  date_ist: string;
  daily_limit: number | null;
  used_today: number;
  remaining_today: number | null;
  is_unlimited: boolean;
  resets_at_ist: string;
}

export interface DriveStatus {
  connected: boolean;
  email: string | null;
  display_name: string | null;
}

export interface LauncherAppItem {
  id: string;
  name: string;
  href: string;
  domain: string;
  badge: string;
  accent: string;
  icon: string | null;
  iconSvg: string | null;
}

export interface MeResponse {
  authenticated: boolean;
  user: UserProfile;
  quota: QuotaStatus;
  drive: DriveStatus;
  accountsUrl?: string;
}

export interface ExtractedFigure {
  figure_id: string;
  label: string;
  filename: string;
  drive_file_id: string;
  bbox: [number, number, number, number];
  preview_data_uri: string;
}

export interface ExtractedPageResult {
  page: number;
  markdown: string;
  figures: ExtractedFigure[];
  quota: QuotaStatus;
}

export type OutputMode = "zip" | "json" | "both";
export type DpiOption = "250" | "300";
export type ConcurrencyOption = "1" | "2" | "3";
export type EngineOption = "non_ai" | "ai";
