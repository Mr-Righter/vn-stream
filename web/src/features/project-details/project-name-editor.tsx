import { Alert, Button, Flex, Input, Modal, Space, type InputRef } from 'antd';
import { Pencil } from 'lucide-react';
import { useId, useRef, useState } from 'react';
import type { Project } from '../../api/types.js';
import { messageOf, t, type MessageInput } from '../../ui/preferences-store.js';

export function ProjectNameEditor({
  game,
  rename,
}: {
  game: Project;
  rename: (name: string | null) => Promise<void>;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState<'name' | 'automatic' | null>(null);
  const [error, setError] = useState<MessageInput | null>(null);
  const input = useRef<InputRef>(null);
  const inputId = useId();
  const errorId = useId();
  const unavailable = !game.available || !!game.deletion;

  async function save(value: string | null) {
    if (saving || unavailable) return;
    const name = value === null ? null : value.trim();
    if (
      value !== null &&
      (!name || Array.from(name).length > 512 || /[\p{Cc}\p{Cs}\p{Zl}\p{Zp}]/u.test(value))
    ) {
      setError('projects.nameInvalid');
      input.current?.focus();
      return;
    }
    setSaving(name === null ? 'automatic' : 'name');
    setError(null);
    try {
      await rename(name);
      setDraft(null);
    } catch (error) {
      setError(messageOf(error, 'projects.nameWriteFailed'));
    } finally {
      setSaving(null);
    }
  }

  return (
    <>
      <Space wrap size="small" className="vn-project-name">
        <span>{game.name}</span>
        <Button
          type="link"
          size="small"
          icon={<Pencil size={16} aria-hidden="true" />}
          disabled={unavailable}
          onClick={() => {
            setError(null);
            setDraft(game.name);
          }}
        >
          {t('projects.rename')}
        </Button>
      </Space>
      <Modal
        getContainer={() => document.querySelector<HTMLElement>('.vn-app') ?? document.body}
        open={draft !== null}
        title={t('projects.rename')}
        afterOpenChange={(open) => {
          if (open) input.current?.focus({ cursor: 'all' });
        }}
        onCancel={() => {
          if (!saving) setDraft(null);
        }}
        onOk={() => {
          if (draft !== null) void save(draft);
        }}
        okText={t('projects.saveName')}
        cancelText={t('ui.cancel')}
        confirmLoading={saving === 'name'}
        closable={!saving}
        keyboard={!saving}
        mask={{ closable: !saving }}
        cancelButtonProps={{ disabled: !!saving }}
        okButtonProps={{ disabled: unavailable || saving === 'automatic' }}
        footer={(_, { CancelBtn, OkBtn }) => (
          <Space wrap>
            {game.custom_name && (
              <Button
                disabled={unavailable || saving === 'name'}
                loading={saving === 'automatic'}
                onClick={() => void save(null)}
              >
                {t('projects.resetName')}
              </Button>
            )}
            <CancelBtn />
            <OkBtn />
          </Space>
        )}
      >
        <Flex vertical gap="small">
          <label htmlFor={inputId}>{t('ui.gameName')}</label>
          <Input
            id={inputId}
            ref={input}
            value={draft ?? ''}
            disabled={unavailable || !!saving}
            status={error === 'projects.nameInvalid' ? 'error' : undefined}
            aria-invalid={error === 'projects.nameInvalid' || undefined}
            aria-describedby={error ? errorId : undefined}
            onChange={(event) => {
              setError(null);
              setDraft(event.currentTarget.value);
            }}
            onPressEnter={(event) => {
              if (!event.nativeEvent.isComposing) void save(event.currentTarget.value);
            }}
          />
          {error && <Alert id={errorId} title={t(error)} type="error" showIcon />}
        </Flex>
      </Modal>
    </>
  );
}
