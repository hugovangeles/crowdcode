export const PROJECT_ROLES = ["project_admin", "product_owner", "developer", "observer"] as const;
export type ProjectRole = (typeof PROJECT_ROLES)[number];

export const ROLE_INFO: Record<string, { label: string; help: string }> = {
  project_admin: { label: "Project admin", help: "Manages members, invite links and project settings." },
  product_owner: { label: "Product owner", help: "Approves decisions and resolves conflicts." },
  developer: { label: "Developer", help: "Submits prompts and works with the coding agent." },
  observer: { label: "Observer", help: "Read-only access." },
  organization_owner: { label: "Workspace owner", help: "Owns the workspace this project belongs to." },
};

export function roleLabel(role: string): string {
  return ROLE_INFO[role]?.label ?? role;
}
