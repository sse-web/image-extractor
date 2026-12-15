export interface UserProfile {
  id: string;
  name: string;
  username: string;
  email: string;
  avatar: string;
  role: string;
}

export interface QuotaStatus {
  date_ist: string;
  daily_limit: number | null;
  used_today: number;
  remaining_today: number | null;
  is_unlimited: boolean;
  resets_at_ist: string;
}

export interface MeResponse {
  user: UserProfile;
  quota: QuotaStatus;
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
