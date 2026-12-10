import type { ReactNode, SVGProps } from "react";

import { cn } from "./cn";

type IconProps = Omit<SVGProps<SVGSVGElement>, "children"> & {
  /** Texto para leitores de tela. Sem ele, o ícone é decorativo (`aria-hidden`). */
  title?: string;
};

/**
 * Ícones de traço (24×24, stroke 2) desenhados para o Veriditi, sem dependência externa.
 * Herdam a cor do texto (`currentColor`) e o tamanho padrão é `size-5`.
 */
function icon(paths: ReactNode, displayName: string) {
  function Icon({ title, className, ...rest }: IconProps) {
    return (
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
        className={cn("size-5 shrink-0", className)}
        role={title ? "img" : undefined}
        aria-hidden={title ? undefined : true}
        aria-label={title}
        focusable="false"
        {...rest}
      >
        {paths}
      </svg>
    );
  }
  Icon.displayName = displayName;
  return Icon;
}

export const CheckIcon = icon(<path d="m5 12.5 4.5 4.5L19 7.5" />, "CheckIcon");

export const CheckCircleIcon = icon(
  <>
    <circle cx="12" cy="12" r="9" />
    <path d="m8.5 12.3 2.4 2.4 4.6-5" />
  </>,
  "CheckCircleIcon",
);

export const AlertTriangleIcon = icon(
  <>
    <path d="M10.3 4.2 2.9 17a2 2 0 0 0 1.7 3h14.8a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0Z" />
    <path d="M12 9.5v4" />
    <path d="M12 17h.01" />
  </>,
  "AlertTriangleIcon",
);

export const XCircleIcon = icon(
  <>
    <circle cx="12" cy="12" r="9" />
    <path d="m9.2 9.2 5.6 5.6M14.8 9.2l-5.6 5.6" />
  </>,
  "XCircleIcon",
);

export const InfoIcon = icon(
  <>
    <circle cx="12" cy="12" r="9" />
    <path d="M12 11v5" />
    <path d="M12 8h.01" />
  </>,
  "InfoIcon",
);

export const ClockIcon = icon(
  <>
    <circle cx="12" cy="12" r="9" />
    <path d="M12 7.5V12l3 2" />
  </>,
  "ClockIcon",
);

export const MailIcon = icon(
  <>
    <rect x="3" y="5" width="18" height="14" rx="2" />
    <path d="m4 7 8 6 8-6" />
  </>,
  "MailIcon",
);

export const LockIcon = icon(
  <>
    <rect x="4.5" y="10.5" width="15" height="10" rx="2" />
    <path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" />
  </>,
  "LockIcon",
);

export const ShieldCheckIcon = icon(
  <>
    <path d="M12 3 5 5.8v5.7c0 4.3 3 8 7 9.5 4-1.5 7-5.2 7-9.5V5.8L12 3Z" />
    <path d="m9 12 2.2 2.2 4-4.4" />
  </>,
  "ShieldCheckIcon",
);

export const HashIcon = icon(<path d="M9 4 7 20M17 4l-2 16M4.5 9h16M3.5 15h16" />, "HashIcon");

export const HistoryIcon = icon(
  <>
    <path d="M3.5 12a8.5 8.5 0 1 0 2.5-6" />
    <path d="M3.5 4.5V9H8" />
    <path d="M12 8v4l2.5 1.5" />
  </>,
  "HistoryIcon",
);

export const CopyIcon = icon(
  <>
    <rect x="8.5" y="8.5" width="12" height="12" rx="2" />
    <path d="M15.5 8.5V5.5a2 2 0 0 0-2-2h-8a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h3" />
  </>,
  "CopyIcon",
);

export const MenuIcon = icon(<path d="M4 6.5h16M4 12h16M4 17.5h16" />, "MenuIcon");

export const CloseIcon = icon(<path d="m6 6 12 12M18 6 6 18" />, "CloseIcon");

export const ArrowLeftIcon = icon(<path d="M19 12H5m6-6-6 6 6 6" />, "ArrowLeftIcon");

export const ArrowRightIcon = icon(<path d="M5 12h14m-6-6 6 6-6 6" />, "ArrowRightIcon");

export const HomeIcon = icon(
  <>
    <path d="m3.5 10.5 8.5-7 8.5 7" />
    <path d="M5.5 9v11h13V9" />
    <path d="M10 20v-5.5h4V20" />
  </>,
  "HomeIcon",
);

export const FileCheckIcon = icon(
  <>
    <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z" />
    <path d="M14 3v5h5" />
    <path d="m9 14 2 2 4-4" />
  </>,
  "FileCheckIcon",
);

export const CoinsIcon = icon(
  <>
    <ellipse cx="9" cy="7" rx="6" ry="3" />
    <path d="M3 7v4c0 1.7 2.7 3 6 3s6-1.3 6-3V7" />
    <path d="M3 11v4c0 1.7 2.7 3 6 3 1.2 0 2.3-.2 3.2-.5" />
    <ellipse cx="16" cy="15" rx="5" ry="2.5" />
    <path d="M11 15v3c0 1.4 2.2 2.5 5 2.5s5-1.1 5-2.5v-3" />
  </>,
  "CoinsIcon",
);

export const UserIcon = icon(
  <>
    <circle cx="12" cy="8" r="4" />
    <path d="M4.5 20.5c1.2-3.6 4.1-5.5 7.5-5.5s6.3 1.9 7.5 5.5" />
  </>,
  "UserIcon",
);

export const LogOutIcon = icon(
  <>
    <path d="M9.5 20.5h-4a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2h4" />
    <path d="m15.5 16.5 4.5-4.5-4.5-4.5" />
    <path d="M20 12H9.5" />
  </>,
  "LogOutIcon",
);

export const RefreshIcon = icon(
  <>
    <path d="M20.5 12a8.5 8.5 0 0 1-15 5.5" />
    <path d="M3.5 12a8.5 8.5 0 0 1 15-5.5" />
    <path d="M18.5 3v3.5H15M5.5 21v-3.5H9" />
  </>,
  "RefreshIcon",
);

export const SearchIcon = icon(
  <>
    <circle cx="11" cy="11" r="6.5" />
    <path d="m16 16 4.5 4.5" />
  </>,
  "SearchIcon",
);

export const EyeIcon = icon(
  <>
    <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" />
    <circle cx="12" cy="12" r="3" />
  </>,
  "EyeIcon",
);

export const BuildingIcon = icon(
  <>
    <rect x="4.5" y="3.5" width="10" height="17" rx="1" />
    <rect x="14.5" y="9.5" width="5" height="11" rx="1" />
    <path d="M7.5 7h1M11 7h1M7.5 11h1M11 11h1M7.5 15h1M11 15h1" />
  </>,
  "BuildingIcon",
);

export const UsersIcon = icon(
  <>
    <circle cx="9" cy="8" r="3.2" />
    <path d="M3.3 20c.9-3.1 3-4.9 5.7-4.9s4.8 1.8 5.7 4.9" />
    <path d="M14.8 6.3a3 3 0 0 1 0 5.8" />
    <path d="M16.2 15.4c2 .4 3.5 1.9 4.2 4.3" />
  </>,
  "UsersIcon",
);

export const EyeOffIcon = icon(
  <>
    <path d="M3.5 3.5l17 17" />
    <path d="M10.6 5.7A10 10 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a16 16 0 0 1-3.6 4.3M6.4 6.9A16 16 0 0 0 2.5 12S6 18.5 12 18.5a9.8 9.8 0 0 0 3.2-.5" />
    <path d="M9.9 10.1a3 3 0 0 0 4 4" />
  </>,
  "EyeOffIcon",
);
