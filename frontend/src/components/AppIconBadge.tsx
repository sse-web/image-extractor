"use client";

import { useState } from "react";

function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length >= 2) return `${words[0][0]}${words[1][0]}`.toUpperCase();
  return name.slice(0, 2).toUpperCase() || "AP";
}

export function AppIconBadge({
  name,
  accent,
  icon,
  iconSvg,
  size = "md",
}: {
  name: string;
  accent: string;
  icon: string | null;
  iconSvg: string | null;
  size?: "sm" | "md" | "lg";
}) {
  const [imgFailed, setImgFailed] = useState(false);

  const dims =
    size === "sm"
      ? "h-9 w-9 rounded-xl p-1.5 text-xs"
      : size === "lg"
        ? "h-14 w-14 rounded-2xl p-3 text-base"
        : "h-11 w-11 rounded-2xl p-2 text-xs";

  if (iconSvg) {
    return (
      <span
        className={`inline-flex shrink-0 items-center justify-center [&>svg]:h-full [&>svg]:w-full ${dims}`}
        style={{
          backgroundColor: `${accent}1c`,
          color: accent,
          border: `1px solid ${accent}40`,
        }}
        dangerouslySetInnerHTML={{ __html: iconSvg }}
      />
    );
  }

  if (icon && !imgFailed) {
    return (
      <span
        className={`inline-flex shrink-0 items-center justify-center overflow-hidden ${dims}`}
        style={{
          backgroundColor: `${accent}16`,
          border: `1px solid ${accent}38`,
        }}
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={icon}
          alt={name}
          onError={() => setImgFailed(true)}
          className="h-full w-full rounded-xl object-contain"
        />
      </span>
    );
  }

  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center font-black tracking-tight ${dims}`}
      style={{
        backgroundColor: `${accent}1e`,
        color: accent,
        border: `1px solid ${accent}45`,
      }}
    >
      {initials(name)}
    </span>
  );
}
