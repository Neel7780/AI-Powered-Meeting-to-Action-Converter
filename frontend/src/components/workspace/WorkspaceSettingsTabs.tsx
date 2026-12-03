import { NavLink } from "react-router-dom";

const tabs = [
  { label: "General", to: "/settings/workspace" },
  { label: "GitHub Integration", to: "/settings/github" },
  { label: "Slack Integration", to: "/settings/slack" },
  { label: "Team & Roles", to: "/team" },
];

/** Shared horizontal navigation tabs across workspace configuration views. */
export default function WorkspaceSettingsTabs() {
  return (
    <nav
      aria-label="Workspace settings sections"
      className="flex items-center gap-6 border-b border-white/10"
    >
      {tabs.map((tab) => (
        <NavLink
          key={tab.to}
          to={tab.to}
          className={({ isActive }) =>
            `border-b-2 pb-2.5 text-sm font-medium transition-colors ${
              isActive
                ? "border-[var(--dashboard-accent,#ddb1d2)] text-white"
                : "border-transparent text-neutral-400 hover:text-white"
            }`
          }
        >
          {tab.label}
        </NavLink>
      ))}
    </nav>
  );
}
