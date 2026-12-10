export function projectQuery(project?: string, query = "") {
  const params = new URLSearchParams(query);
  if (project) params.set("project", project);
  return params.toString();
}
