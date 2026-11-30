import { requestData, requestResource } from './client.js';
import type {
  ProjectNameRequest,
  StartRequest,
  Stream,
  WindowsLaunchEntryRequest,
} from './generated/types.gen.js';
import type { Session } from './player.js';
import type { Engine, Project, ProjectDeletion } from './types.js';

export const listProjects = () => requestData<Project[]>('projects');
export async function refreshProjects() {
  const { data, headers, envelope } = await requestResource<Project[]>('projects/refresh', {
    method: 'POST',
  });
  const discovery = envelope.discovery as { added_project_ids?: unknown } | undefined;
  const added = discovery?.added_project_ids;
  const addedIds = Array.isArray(added) ? added.filter((id): id is string => typeof id === 'string') : [];
  return { data, headers, addedIds };
}
export const updateLaunchEntry = (projectId: string, entry: string) => {
  const body: WindowsLaunchEntryRequest = { entry };
  return requestData<Project>(`projects/${encodeURIComponent(projectId)}/launch-entry`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
};
export const updateProjectName = (projectId: string, name: string | null) => {
  const body: ProjectNameRequest = { name };
  return requestData<Project>(`projects/${encodeURIComponent(projectId)}/name`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
};
export const listEngines = () => requestData<Engine[]>('engines');
export const startProject = (projectId: string, runtimeId: string | null) => {
  const body: StartRequest = { runtime_id: runtimeId };
  return requestData<Session>(`projects/${encodeURIComponent(projectId)}/start`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
};
export const getStream = () => requestData<Stream>('stream');
export const deleteProject = (projectId: string) =>
  requestData<ProjectDeletion>(`projects/${encodeURIComponent(projectId)}`, { method: 'DELETE' });
export const getProjectDeletion = (taskId: string) =>
  requestData<ProjectDeletion>(`tasks/project-deletions/${encodeURIComponent(taskId)}`);
export const retryProjectDeletion = (taskId: string) =>
  requestData<ProjectDeletion>(`tasks/project-deletions/${encodeURIComponent(taskId)}/retry`, {
    method: 'POST',
  });
