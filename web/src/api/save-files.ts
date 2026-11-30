import { contentAPI, contentURL } from './content-client.js';
import type {
  SaveFilesDelete,
  SaveFilesEntry,
  SaveFilesPreview,
  SaveFilesResult,
  SaveFilesUpload,
  SaveFilesUploadSource,
} from './generated/types.gen.js';

export const saveFilesPath = (projectId: string) =>
  `projects/${encodeURIComponent(projectId)}/save-files`;

const entryPath = (path: string, id: string) => `${path}/${encodeURIComponent(id)}`;

export const previewSaveFileUpload = (path: string, selection: SaveFilesUploadSource) =>
  contentAPI<SaveFilesPreview>(`${path}/upload-preview`, selection);

export const applySaveFileUpload = (path: string, body: SaveFilesUpload) =>
  contentAPI<SaveFilesResult>(`${path}/upload`, body);

export const previewSaveFileDeletion = (path: string, id: string) =>
  contentAPI<SaveFilesPreview>(`${entryPath(path, id)}/delete-preview`);

export const deleteSaveFile = (path: string, id: string, body: SaveFilesDelete) =>
  contentAPI<SaveFilesResult>(entryPath(path, id), body, 'DELETE');

export const saveFileThumbnailURL = (path: string, entry: SaveFilesEntry) =>
  contentURL(
    `${entryPath(path, entry.id)}/thumbnail?mtime=${encodeURIComponent(entry.modified_at)}`,
  );

export const saveFileDownloadURL = (path: string, id: string) =>
  contentURL(`${entryPath(path, id)}/download`);

export const saveFileBackupURL = (path: string, id: string) =>
  contentURL(`${path}/backups/${encodeURIComponent(id)}`);
