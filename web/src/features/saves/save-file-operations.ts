import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import type { SaveFilesPreview, SaveFilesResult } from '../../api/generated/types.gen.js';
import {
  applySaveFileUpload,
  deleteSaveFile,
  previewSaveFileDeletion,
  previewSaveFileUpload,
} from '../../api/save-files.js';
import { messageOf, type Message } from '../../ui/preferences-store.js';
import { DirectoryUpload } from '../imports/directory-uploads.js';

type Review = {
  preview: SaveFilesPreview;
  requestId: string;
} & ({ kind: 'upload'; uploadId: string; targetId: string } | { kind: 'delete'; entryId: string });
type Phase = 'restoring' | 'uploading' | 'previewing' | 'confirming' | 'cancelling';

export function useSaveFileOperations(
  path: string,
  enabled: boolean,
  writeLocked: boolean,
  refresh: () => void,
) {
  const [, renderUpload] = useReducer((version) => version + 1, 0);
  const [upload] = useState(
    () =>
      new DirectoryUpload(renderUpload, {
        resourcePath: `${path}/uploads`,
        storageKey: `vn-stream:${path}:directory-upload`,
        selectionMode: 'files',
      }),
  );
  const restoreStarted = useRef(false);
  const [phase, setPhase] = useState<Phase | null>(null);
  const [restoreError, setRestoreError] = useState<Message | null>(null);
  const [error, setError] = useState<Message | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [result, setResult] = useState<SaveFilesResult | null>(null);

  const restore = useCallback(async () => {
    setPhase('restoring');
    setRestoreError(null);
    try {
      await upload.restore();
    } catch (failure) {
      setRestoreError(messageOf(failure, 'common.networkFailed'));
    } finally {
      setPhase(null);
    }
  }, [upload]);

  useEffect(() => {
    if (!enabled || restoreStarted.current) return;
    restoreStarted.current = true;
    void restore();
  }, [enabled, restore]);

  function choose(files: FileList | null) {
    setError(null);
    try {
      upload.choose(files);
    } catch (failure) {
      setError(messageOf(failure));
    }
  }

  async function stage(targetId: string) {
    if (writeLocked || phase || restoreError || !upload.ready) return;
    setError(null);
    try {
      setPhase('uploading');
      const uploadId = await upload.upload();
      setPhase('previewing');
      const preview = await previewSaveFileUpload(path, {
        upload_id: uploadId,
        target_id: targetId,
      });
      setReview({ kind: 'upload', preview, requestId: crypto.randomUUID(), uploadId, targetId });
    } catch (failure) {
      if (!(failure instanceof DOMException && failure.name === 'AbortError')) {
        setError(messageOf(failure, 'common.networkFailed'));
      }
    } finally {
      setPhase((current) => (current === 'cancelling' ? current : null));
    }
  }

  async function cancelUpload() {
    setError(null);
    setPhase('cancelling');
    try {
      await upload.cancel();
    } catch (failure) {
      setError(messageOf(failure, 'common.networkFailed'));
    } finally {
      setPhase(null);
    }
  }

  async function reviewDeletion(entryId: string) {
    if (writeLocked || phase) return;
    setError(null);
    setPhase('previewing');
    try {
      const preview = await previewSaveFileDeletion(path, entryId);
      setReview({ kind: 'delete', preview, requestId: crypto.randomUUID(), entryId });
    } catch (failure) {
      setError(messageOf(failure, 'common.networkFailed'));
    } finally {
      setPhase(null);
    }
  }

  function closeReview() {
    setReview(null);
    setError(null);
  }

  async function apply() {
    if (!review || writeLocked || phase) return;
    setError(null);
    setPhase('confirming');
    const confirmation = { revision: review.preview.revision, request_id: review.requestId };
    try {
      const completed =
        review.kind === 'delete'
          ? await deleteSaveFile(path, review.entryId, confirmation)
          : await applySaveFileUpload(path, {
              ...confirmation,
              target_id: review.targetId,
              upload_id: review.uploadId,
            });
      if (review.kind === 'upload') upload.detach();
      setResult(completed);
      setReview(null);
      refresh();
    } catch (failure) {
      const reason = messageOf(failure, 'common.networkFailed');
      setError(reason);
      if (reason.code === 'saves.changed' || reason.code === 'saveFiles.invalidTarget') {
        setReview(null);
        refresh();
      }
    } finally {
      setPhase(null);
    }
  }

  return {
    upload,
    phase,
    restore,
    restoreError,
    error,
    review,
    result,
    choose,
    stage,
    cancelUpload,
    reviewDeletion,
    closeReview,
    apply,
  };
}
