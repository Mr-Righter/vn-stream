import { Alert, Button, Card, Modal, Select, Space, Spin, Tag, Typography } from 'antd';
import { Download, FileUp, RefreshCw, Trash2 } from 'lucide-react';
import { useId, useReducer, useRef, useState } from 'react';
import { useContent } from '../../api/content-client.js';
import type {
  SaveFilesEntry,
  SaveFilesImportedEntry,
  SaveFilesStatus,
  SaveFilesTarget,
} from '../../api/generated/types.gen.js';
import {
  saveFileBackupURL,
  saveFileDownloadURL,
  saveFilesPath,
  saveFileThumbnailURL,
} from '../../api/save-files.js';
import { FileIcon } from '../../ui/content-ui.js';
import { bytes, date } from '../../ui/format.js';
import { t } from '../../ui/preferences-store.js';
import { TaskProgress } from '../../ui/task-progress.js';
import { useSaveFileOperations } from './save-file-operations.js';
import { WindowsSavesPage } from './windows-saves-page.js';

export function SaveFilesPage({
  projectId,
  active,
  canView,
  canManage,
  windowsImport,
  sessionBlocksWrites,
}: {
  projectId: string;
  active: boolean;
  canView: boolean;
  canManage: boolean;
  windowsImport: boolean;
  sessionBlocksWrites: boolean;
}) {
  const path = saveFilesPath(projectId);
  const headingId = useId();
  const importedHeadingId = useId();
  const [version, refresh] = useReducer((value) => value + 1, 0);
  const listing = useContent<SaveFilesStatus>(path, version * 2 + Number(sessionBlocksWrites), {
    enabled: active && canView,
  });
  const writeLocked =
    sessionBlocksWrites || listing.loading || !!listing.error || !listing.value?.writable;
  const entries = listing.value?.entries ?? [];
  const importedEntries = windowsImport ? (listing.value?.imported_entries ?? []) : [];
  const operations = useSaveFileOperations(path, active && canManage, writeLocked, refresh);

  return (
    <>
      {active && canView && (
        <section id="native-save-files" className="vn-content-page" aria-labelledby={headingId}>
          <div className="vn-content-toolbar">
            <Typography.Title level={3} id={headingId}>
              {t('saveFiles.title')}
            </Typography.Title>
            <Button
              icon={<RefreshCw size={16} aria-hidden />}
              onClick={refresh}
              disabled={listing.loading || !!operations.phase}
            >
              {t('saveFiles.refresh')}
            </Button>
          </div>
          {listing.loading && <Spin aria-label={t('ui.loadingFiles')} />}
          {listing.error && <Alert type="error" showIcon title={t(listing.error)} />}
          {listing.value?.truncated && (
            <Alert type="info" showIcon title={t('saveFiles.truncated')} />
          )}
          {canManage && listing.value && (
            <UploadControls
              targets={listing.value.targets}
              writeLocked={writeLocked}
              writable={listing.value.writable && !sessionBlocksWrites}
              sessionBlocksWrites={sessionBlocksWrites}
              operations={operations}
            />
          )}
          {operations.error && !operations.review && (
            <Alert type="error" showIcon title={t(operations.error)} />
          )}
          {operations.result && (
            <Alert
              type="success"
              showIcon
              title={t('saves.done')}
              description={
                operations.result.backup_id && (
                  <Button
                    href={saveFileBackupURL(path, operations.result.backup_id)}
                    icon={<Download size={16} aria-hidden />}
                    download
                  >
                    {t('saveFiles.downloadBackup')}
                  </Button>
                )
              }
            />
          )}
          {entries.length ? (
            <ul className="vn-save-file-list">
              {entries.map((entry) => (
                <SaveFileRow
                  key={entry.id}
                  entry={entry}
                  path={path}
                  canManage={canManage}
                  writeLocked={writeLocked || !!operations.phase}
                  remove={operations.reviewDeletion}
                />
              ))}
            </ul>
          ) : (
            listing.value &&
            !importedEntries.length && (
              <Typography.Text type="secondary">{t('saveFiles.empty')}</Typography.Text>
            )
          )}
          <SaveFilesReview operations={operations} writeLocked={writeLocked} />
        </section>
      )}
      {active && canView && importedEntries.length > 0 && (
        <section
          id="imported-save-files"
          className="vn-content-page"
          aria-labelledby={importedHeadingId}
        >
          <div className="vn-content-toolbar">
            <Typography.Title level={3} id={importedHeadingId}>
              {t('saveFiles.importedTitle')}
            </Typography.Title>
          </div>
          <ul className="vn-save-file-list">
            {importedEntries.map((entry) => (
              <SaveFileRow key={entry.id} entry={entry} path={path} />
            ))}
          </ul>
        </section>
      )}
      {windowsImport && (
        <WindowsSavesPage
          projectId={projectId}
          active={active}
          sessionBlocksWrites={sessionBlocksWrites}
          onApplied={refresh}
        />
      )}
    </>
  );
}

type Operations = ReturnType<typeof useSaveFileOperations>;

function UploadControls({
  targets,
  writeLocked,
  writable,
  sessionBlocksWrites,
  operations,
}: {
  targets: SaveFilesTarget[];
  writeLocked: boolean;
  writable: boolean;
  sessionBlocksWrites: boolean;
  operations: Operations;
}) {
  const input = useRef<HTMLInputElement>(null);
  const targetLabelId = useId();
  const [target, setTarget] = useState<string>();
  const chosenTarget = targets.find(({ id }) => id === target)?.id;
  const { phase, upload, restoreError } = operations;
  const unavailable = writeLocked || !!phase || !!restoreError || !targets.length;
  const selectionDisabled = unavailable || upload.snapshot?.state === 'complete';
  const selected = upload.selection?.files ?? upload.snapshot?.files;

  return (
    <Card size="small" title={t('saves.upload')}>
      <div className="vn-save-file-fields">
        {!writable && (
          <Alert
            type="info"
            showIcon
            title={t(sessionBlocksWrites ? 'saves.stopFirst' : 'content.busy')}
          />
        )}
        {!targets.length && <Alert type="info" showIcon title={t('saveFiles.noTargets')} />}
        {restoreError && (
          <Alert
            type="error"
            showIcon
            title={t(restoreError)}
            action={<Button onClick={() => void operations.restore()}>{t('ui.retry')}</Button>}
          />
        )}
        <input
          ref={input}
          type="file"
          multiple
          hidden
          disabled={selectionDisabled}
          aria-label={t('saveFiles.chooseFiles')}
          onChange={(event) => {
            operations.choose(event.currentTarget.files);
            event.currentTarget.value = '';
          }}
        />
        <Space wrap>
          <Button
            icon={<FileUp size={16} aria-hidden />}
            disabled={selectionDisabled}
            onClick={() => input.current?.click()}
          >
            {t('saveFiles.chooseFiles')}
          </Button>
          {(upload.active || phase === 'uploading') && (
            <Button
              disabled={!!phase && phase !== 'uploading'}
              onClick={() => void operations.cancelUpload()}
            >
              {t('ui.cancelUpload')}
            </Button>
          )}
        </Space>
        {!!selected?.length && (
          <Typography.Text className="vn-save-file-path">
            {selected.map(({ path }) => path).join(' · ')}
          </Typography.Text>
        )}
        {upload.needsSelection && <Alert type="info" showIcon title={t('saveFiles.reselect')} />}
        {phase === 'uploading' && (
          <TaskProgress
            status="active"
            label={t('saves.uploading')}
            percent={upload.total > 0 ? (upload.sentBytes / upload.total) * 100 : 0}
          />
        )}
        <Typography.Text id={targetLabelId}>{t('saveFiles.target')}</Typography.Text>
        <Select
          aria-labelledby={targetLabelId}
          value={chosenTarget}
          onChange={setTarget}
          disabled={unavailable}
          placeholder={t('saveFiles.chooseTarget')}
          options={targets.map(({ id, label }) => ({
            value: id,
            label: label === '.' ? t('saveFiles.project') : label,
          }))}
        />
        <Button
          disabled={unavailable || !chosenTarget || !upload.ready}
          onClick={() => chosenTarget && void operations.stage(chosenTarget)}
        >
          {t('saveFiles.previewUpload')}
        </Button>
      </div>
    </Card>
  );
}

function SaveFileRow({
  entry,
  path,
  canManage,
  writeLocked,
  remove,
}: {
  entry: SaveFilesEntry | SaveFilesImportedEntry;
  path: string;
  canManage?: boolean;
  writeLocked?: boolean;
  remove?: (entryId: string) => Promise<void>;
}) {
  const known = 'kind' in entry ? entry : undefined;
  const kind =
    known &&
    {
      slot: known.slot === null ? t('saves.manual') : t('saveFiles.slot', { slot: known.slot }),
      auto: t('saves.auto'),
      quick: t('saves.quick'),
      continue: t('saveFiles.continue'),
      system: t('saves.global'),
    }[known.kind];
  const thumbnail = known?.has_thumbnail ? saveFileThumbnailURL(path, known) : undefined;

  return (
    <li className="vn-save-file-row">
      <SaveThumbnail key={thumbnail} src={thumbnail} />
      <div className="vn-save-file-details">
        <Typography.Text strong className="vn-save-file-path">
          {entry.name}
        </Typography.Text>
        <Typography.Text type="secondary" className="vn-save-file-path">
          {entry.path}
        </Typography.Text>
        <Space size={[8, 4]} wrap>
          {kind && <Tag>{kind}</Tag>}
          <Typography.Text type="secondary">{t(`saveFiles.${entry.scope}`)}</Typography.Text>
          <Typography.Text type="secondary">{date(entry.modified_at)}</Typography.Text>
          <Typography.Text type="secondary">{bytes(entry.size_bytes)}</Typography.Text>
        </Space>
        {known && canManage && remove && (
          <Space wrap>
            <Button
              href={saveFileDownloadURL(path, entry.id)}
              icon={<Download size={16} aria-hidden />}
              download
            >
              {t('saves.download')}
            </Button>
            <Button
              icon={<Trash2 size={16} aria-hidden />}
              disabled={writeLocked}
              onClick={() => void remove(entry.id)}
            >
              {t('saves.delete')}
            </Button>
          </Space>
        )}
      </div>
    </li>
  );
}

function SaveThumbnail({ src }: { src?: string }) {
  const [failed, setFailed] = useState(false);
  return (
    <span className="vn-save-file-thumbnail">
      {src && !failed ? (
        <img src={src} alt="" loading="lazy" onError={() => setFailed(true)} />
      ) : (
        <FileIcon kind="save" size={24} />
      )}
    </span>
  );
}

function SaveFilesReview({
  operations,
  writeLocked,
}: {
  operations: Operations;
  writeLocked: boolean;
}) {
  const { review, phase, error } = operations;
  if (!review) return null;
  const deleting = review.kind === 'delete';
  const confirming = phase === 'confirming';
  const backup = review.preview.files.some(({ action }) => action !== 'add');
  const title = t(deleting ? 'saveFiles.deleteReview' : 'saveFiles.uploadReview', {
    target:
      review.preview.target_label === '.' ? t('saveFiles.project') : review.preview.target_label,
  });
  return (
    <Modal
      className="vn-save-file-dialog"
      open
      title={title}
      keyboard={!confirming}
      closable={!confirming}
      mask={{ closable: false }}
      onCancel={operations.closeReview}
      footer={[
        <Button key="cancel" disabled={confirming} onClick={operations.closeReview}>
          {t('ui.cancel')}
        </Button>,
        <Button
          key="confirm"
          type="primary"
          danger={backup}
          aria-busy={confirming}
          disabled={writeLocked || confirming}
          onClick={() => void operations.apply()}
        >
          {t(deleting ? 'saveFiles.confirmDelete' : 'saveFiles.confirmUpload')}
        </Button>,
      ]}
    >
      <div className="vn-save-file-fields">
        {review.preview.system && (
          <Alert type="warning" showIcon title={t('saveFiles.systemWarning')} />
        )}
        {backup && <Alert type="info" showIcon title={t('saveFiles.backupNote')} />}
        {error && <Alert type="error" showIcon title={t(error)} />}
        <ul className="vn-save-preview-files" aria-label={title}>
          {review.preview.files.map(({ path, size_bytes, action }) => (
            <li key={path}>
              <span className="vn-save-file-path">{path}</span>
              <Typography.Text type="secondary">{bytes(size_bytes)}</Typography.Text>
              <Tag color={action === 'add' ? 'success' : 'warning'}>
                {t(`saveFiles.action.${action}`)}
              </Tag>
            </li>
          ))}
        </ul>
      </div>
    </Modal>
  );
}
