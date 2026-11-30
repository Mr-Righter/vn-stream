import { Alert, Button, Card, Select, Space, Spin, Tag, Typography } from 'antd';
import { Download, Folder } from 'lucide-react';
import { useCallback, useEffect, useId, useReducer, useRef, useState } from 'react';
import { useContent } from '../../api/content-client.js';
import type {
  WindowsSavePreview,
  WindowsSaveResult,
  WindowsSaveSource,
  WindowsSaveStatus,
} from '../../api/generated/types.gen.js';
import {
  applyWindowsSaves,
  previewWindowsSaves,
  windowsSaveBackupURL,
  windowsSavesPath,
} from '../../api/windows-saves.js';
import { bytes } from '../../ui/format.js';
import { messageOf, t, type Message } from '../../ui/preferences-store.js';
import { TaskProgress } from '../../ui/task-progress.js';
import { DirectoryUpload } from '../imports/directory-uploads.js';

type Review = { source: WindowsSaveSource; data: WindowsSavePreview; requestId: string };
type Busy = 'uploading' | 'previewing' | 'applying' | 'cancelling';

export function WindowsSavesPage({
  projectId,
  active,
  sessionBlocksWrites,
  onApplied,
}: {
  projectId: string;
  active: boolean;
  sessionBlocksWrites: boolean;
  onApplied?: () => void;
}) {
  const path = windowsSavesPath(projectId);
  const folderInput = useRef<HTMLInputElement>(null);
  const targetLabelId = useId();
  const [refresh, reload] = useReducer((version) => version + 1, 0);
  const status = useContent<WindowsSaveStatus>(path, refresh * 2 + Number(sessionBlocksWrites), {
    enabled: active,
  });
  const [, renderUpload] = useReducer((revision) => revision + 1, 0);
  const [directory] = useState(
    () =>
      new DirectoryUpload(renderUpload, {
        resourcePath: `${path}/uploads`,
        storageKey: `vn-stream:${path}:directory-upload`,
        invalidFolderMessage: 'windowsSaves.invalidFolder',
      }),
  );
  const restoreStarted = useRef(false);
  const [restoring, setRestoring] = useState(true);
  const [restoreError, setRestoreError] = useState<Message | null>(null);
  const [target, setTarget] = useState<string>();
  const [review, setReview] = useState<Review | null>(null);
  const [result, setResult] = useState<WindowsSaveResult | null>(null);
  const [busy, setBusy] = useState<Busy | null>(null);
  const [error, setError] = useState<Message | null>(null);

  const restore = useCallback(async () => {
    setRestoring(true);
    setRestoreError(null);
    try {
      await directory.restore();
    } catch (error) {
      setRestoreError(messageOf(error, 'common.networkFailed'));
    } finally {
      setRestoring(false);
    }
  }, [directory]);

  useEffect(() => {
    if (!active || restoreStarted.current) return;
    restoreStarted.current = true;
    void restore();
  }, [active, restore]);

  const listing = status.value;
  const targets = listing?.targets ?? [];
  const chosenTarget = targets.find(({ id }) => id === target)?.id;
  const bundledTarget = listing?.bundled_target;
  const writable = listing?.writable && !sessionBlocksWrites;
  const locked = !writable || status.loading || !!status.error || !!busy;
  const personalLocked = locked || restoring || !!restoreError || !targets.length;
  const folderLocked =
    personalLocked || !directory.supported || directory.snapshot?.state === 'complete';
  const reviewTargetMatches =
    review?.source.target_id ===
    (review?.source.source === 'bundled' ? bundledTarget : chosenTarget);

  function clearReview() {
    setReview(null);
    setError(null);
  }

  function chooseFolder(files: FileList | null) {
    clearReview();
    try {
      directory.choose(files);
    } catch (error) {
      setError(messageOf(error));
    }
  }

  async function cancelUpload() {
    clearReview();
    setBusy('cancelling');
    try {
      await directory.cancel();
    } catch (error) {
      setError(messageOf(error, 'common.networkFailed'));
    } finally {
      setBusy(null);
    }
  }

  async function preview(source: WindowsSaveSource) {
    if (locked) return;
    clearReview();
    try {
      if (source.source === 'upload') {
        setBusy('uploading');
        source = { ...source, upload_id: await directory.upload() };
      }
      setBusy('previewing');
      const data = await previewWindowsSaves(path, source);
      setReview({ source, data, requestId: crypto.randomUUID() });
    } catch (error) {
      setError(messageOf(error, 'common.networkFailed'));
    } finally {
      setBusy(null);
    }
  }

  async function apply() {
    if (!review || locked || !reviewTargetMatches) return;
    setError(null);
    setBusy('applying');
    try {
      const data = await applyWindowsSaves(path, {
        ...review.source,
        revision: review.data.revision,
        request_id: review.requestId,
      });
      if (review.source.source === 'upload') directory.detach();
      setResult(data);
      setReview(null);
      reload();
      onApplied?.();
    } catch (error) {
      const reason = messageOf(error, 'common.networkFailed');
      setError(reason);
      if (reason.code === 'saves.changed' || reason.code === 'windowsSaves.invalidTarget') {
        setReview(null);
        reload();
      }
    } finally {
      setBusy(null);
    }
  }

  if (!active) return null;
  return (
    <section id="windows-saves" aria-label={t('saves.title')} className="vn-content-page">
      {status.loading && <Spin aria-label={t('ui.loadingFiles')} />}
      {status.error && (
        <Alert
          type="error"
          showIcon
          title={t(status.error)}
          action={<Button onClick={reload}>{t('ui.retry')}</Button>}
        />
      )}
      {listing && (
        <>
          {!writable && <Alert type="info" showIcon title={t('windowsSaves.unwritable')} />}
          {!listing.prefix_ready && (
            <Alert type="info" showIcon title={t('windowsSaves.prefixNotReady')} />
          )}
          {!targets.length && listing.prefix_ready && (
            <Alert type="info" showIcon title={t('windowsSaves.noTargets')} />
          )}
          {bundledTarget && (
            <Card size="small">
              <div className="vn-save-file-fields">
                <Typography.Text>{t('windowsSaves.bundledNote')}</Typography.Text>
                <Button
                  disabled={locked}
                  onClick={() => void preview({ source: 'bundled', target_id: bundledTarget })}
                >
                  {t('windowsSaves.bundled')}
                </Button>
              </div>
            </Card>
          )}
          <Card size="small" title={t('windowsSaves.personal')}>
            <div className="vn-save-file-fields">
              <input
                ref={folderInput}
                type="file"
                hidden
                {...{ webkitdirectory: '' }}
                disabled={folderLocked}
                aria-label={t('windowsSaves.chooseFolder')}
                onChange={(event) => chooseFolder(event.target.files)}
              />
              <Space wrap>
                <Button
                  icon={<Folder size={16} aria-hidden />}
                  disabled={folderLocked}
                  onClick={() => {
                    if (folderInput.current) {
                      folderInput.current.value = '';
                      folderInput.current.click();
                    }
                  }}
                >
                  {t('windowsSaves.chooseFolder')}
                </Button>
                {directory.active && (
                  <Button disabled={!!busy || restoring} onClick={() => void cancelUpload()}>
                    {t('ui.cancelUpload')}
                  </Button>
                )}
              </Space>
              {directory.name && (
                <Typography.Text className="vn-save-file-path">
                  {directory.name} · {bytes(directory.total)}
                </Typography.Text>
              )}
              {!directory.supported && (
                <Alert type="warning" showIcon title={t('windowsSaves.folderUnsupported')} />
              )}
              {directory.needsSelection && (
                <Alert
                  type="info"
                  showIcon
                  title={t('ui.reselectTheSameOriginalFolderToContinueUploading')}
                />
              )}
              {restoreError && (
                <Alert
                  type="error"
                  showIcon
                  title={t(restoreError)}
                  action={<Button onClick={() => void restore()}>{t('ui.retry')}</Button>}
                />
              )}
              {busy === 'uploading' && (
                <TaskProgress
                  status="active"
                  label={t('saves.uploading')}
                  percent={directory.total > 0 ? (directory.sentBytes / directory.total) * 100 : 0}
                />
              )}
              <Typography.Text id={targetLabelId}>{t('windowsSaves.target')}</Typography.Text>
              <Select
                aria-labelledby={targetLabelId}
                placeholder={t('windowsSaves.chooseTarget')}
                value={chosenTarget}
                options={targets.map(({ id, label }) => ({ value: id, label }))}
                disabled={personalLocked}
                onChange={(id) => {
                  setTarget(id);
                  clearReview();
                }}
              />
              <Button
                disabled={personalLocked || !chosenTarget || !directory.ready}
                onClick={() => void preview({ source: 'upload', target_id: chosenTarget })}
              >
                {t('windowsSaves.preview')}
              </Button>
            </div>
          </Card>
        </>
      )}
      {error && <Alert type="error" showIcon title={t(error)} />}
      {busy === 'previewing' && <Spin aria-label={t('ui.loadingFiles')} />}
      {review && reviewTargetMatches && (
        <ImportReview
          review={review.data}
          locked={locked}
          applying={busy === 'applying'}
          apply={apply}
        />
      )}
      {result && (
        <Alert
          type="success"
          showIcon
          title={t('windowsSaves.done', { count: result.imported })}
          description={
            result.backup_id && (
              <Button
                href={windowsSaveBackupURL(path, result.backup_id)}
                icon={<Download size={16} aria-hidden />}
                download
              >
                {t('windowsSaves.downloadBackup')}
              </Button>
            )
          }
        />
      )}
    </section>
  );
}

function ImportReview({
  review,
  locked,
  applying,
  apply,
}: {
  review: WindowsSavePreview;
  locked: boolean;
  applying: boolean;
  apply: () => Promise<void>;
}) {
  const overwrites = review.files.some(({ conflict }) => conflict);
  const title = t('windowsSaves.previewTitle', { target: review.target_label });
  return (
    <Card size="small" title={title} className="vn-windows-save-review">
      <div className="vn-save-file-fields">
        {overwrites && <Alert type="warning" showIcon title={t('windowsSaves.overwriteNote')} />}
        <ul className="vn-save-preview-files" tabIndex={0} aria-label={title}>
          {review.files.map((file) => (
            <li key={file.path}>
              <span className="vn-save-file-path">{file.path}</span>
              <Typography.Text type="secondary">{bytes(file.size_bytes)}</Typography.Text>
              <Tag color={file.conflict ? 'warning' : 'success'}>
                {t(file.conflict ? 'windowsSaves.overwrite' : 'windowsSaves.newFile')}
              </Tag>
            </li>
          ))}
        </ul>
        <Button
          type="primary"
          danger={overwrites}
          icon={applying ? <Spin size="small" aria-hidden /> : undefined}
          aria-busy={applying}
          disabled={locked || !review.files.length}
          onClick={() => void apply()}
        >
          {t('windowsSaves.confirm')}
        </Button>
      </div>
    </Card>
  );
}
