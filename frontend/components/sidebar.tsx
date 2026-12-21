"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  ActivityIcon,
  BriefcaseIcon,
  BuildingIcon,
  CalendarIcon,
  ChartIcon,
  CheckSquareIcon,
  ClipboardIcon,
  GridIcon,
  ListIcon,
  MailIcon,
  SearchIcon,
  ServerIcon,
  SettingsIcon,
  TargetIcon,
  UsersIcon,
} from "./icons";
import { ThemeToggle } from "./theme-toggle";

const NAV = [
  { href: "/", label: "Overview", icon: GridIcon },
  { href: "/approvals", label: "Approvals", icon: CheckSquareIcon },
  { href: "/jobs", label: "Jobs", icon: BriefcaseIcon },
  { href: "/applications", label: "Applications", icon: ClipboardIcon },
  { href: "/answer-bank", label: "Answer bank", icon: ListIcon },
  { href: "/schedules", label: "Schedules", icon: CalendarIcon },
  { href: "/providers", label: "Providers", icon: ServerIcon },
  { href: "/emails", label: "Emails", icon: MailIcon },
  { href: "/interviews", label: "Interviews", icon: CalendarIcon },
  { href: "/analytics", label: "Analytics", icon: ChartIcon },
  { href: "/companies", label: "Companies", icon: BuildingIcon },
  { href: "/people", label: "People", icon: UsersIcon },
  { href: "/campaigns", label: "Campaigns", icon: TargetIcon },
  { href: "/job-hunt", label: "Job hunt", icon: SearchIcon },
  { href: "/runs", label: "Discovery runs", icon: ActivityIcon },
  { href: "/settings", label: "Settings", icon: SettingsIcon },
];

export function Sidebar() {
  const pathname = usePathname();
  return (
    <aside className="sidebar">
      <Link href="/" className="brand">
        <span className="brand-mark">L</span>
        <span className="brand-text">
          <span className="brand-name">LeadForge</span>
          <span className="brand-sub">job &amp; contact search</span>
        </span>
      </Link>

      <nav className="nav" aria-label="Primary">
        <div className="nav-label">Workspace</div>
        {NAV.map(({ href, label, icon: Icon }) => {
          const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              className={`nav-link${active ? " active" : ""}`}
              aria-current={active ? "page" : undefined}
              aria-label={label}
              title={label}
            >
              <Icon />
              <span className="nav-text">{label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="sidebar-tools">
        <ThemeToggle />
      </div>

      <div className="sidebar-foot">
        <div>
          <span className="dot" /> local-first
        </div>
        <div>no messages sent · approved only</div>
      </div>
    </aside>
  );
}
