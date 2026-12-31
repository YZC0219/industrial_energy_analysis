import { useState, type FormEvent } from 'react';
import { workbenchApi } from '../api/client';
import type { CodexReasoningEffort, PublicSettings } from '../types/workbench';

interface Props {
  settings: PublicSettings;
  onClose: () => void;
}

export function SettingsModal({ settings, onClose }: Props) {
  const [deepseekModel, setDeepseekModel] = useState(settings.deepseekModel);
  const [deepseekKey, setDeepseekKey] = useState('');
  const [clearKey, setClearKey] = useState(false);
  const [codexPath, setCodexPath] = useState(settings.codexPath);
  const [geminiPath, setGeminiPath] = useState(settings.geminiPath);
  const [codexReasoningEffort, setCodexReasoningEffort] = useState<CodexReasoningEffort>(
    settings.codexReasoningEffort || '',
  );
  const [maxConcurrency, setMaxConcurrency] = useState<number>(settings.maxConcurrency || 1);
  const [timeoutMinutes, setTimeoutMinutes] = useState(settings.timeoutMinutes);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await workbenchApi.updateSettings({
        deepseekModel: deepseekModel.trim() || 'deepseek-chat',
        ...(deepseekKey.trim() ? { deepseekKey: deepseekKey.trim() } : {}),
        ...(clearKey ? { clearKey: true } : {}),
        codexPath: codexPath.trim(),
        geminiPath: geminiPath.trim(),
        codexReasoningEffort,
        maxConcurrency: Number(maxConcurrency),
        timeoutMinutes: Number(timeoutMinutes),
      });
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存设置失败');
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-xs">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="模型与连接设置"
        className="w-full max-w-xl rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl"
      >
        <div className="mb-4 flex items-center justify-between">
          <div>
            <h2 className="text-lg font-semibold text-white">模型连接与安全设置</h2>
            <p className="text-xs text-slate-400">密钥仅落盘于本机配置文件，绝不进入 REST / SSE 响应</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-2.5 py-1 text-sm text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            关闭
          </button>
        </div>

        {error && (
          <div className="mb-4 rounded-lg border border-rose-500/40 bg-rose-950/60 px-3 py-2 text-sm text-rose-200">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block text-xs text-slate-300">
              DeepSeek 模型名
              <input
                value={deepseekModel}
                onChange={e => setDeepseekModel(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-emerald-500 focus:outline-none"
                required
              />
            </label>
            <label className="block text-xs text-slate-300">
              Codex 推理强度（可选覆盖）
              <select
                value={codexReasoningEffort}
                onChange={e => setCodexReasoningEffort(e.target.value as CodexReasoningEffort)}
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-emerald-500 focus:outline-none"
              >
                <option value="">继承本机 config.toml 默认值</option>
                <option value="low">low（快速）</option>
                <option value="medium">medium（均衡）</option>
                <option value="high">high（深度审查）</option>
              </select>
            </label>
          </div>

          <label className="block text-xs text-slate-300">
            DeepSeek API Key（{settings.hasDeepseekKey ? '已配置，留空保持不变' : '未配置'}）
            <input
              type="password"
              autoComplete="off"
              value={deepseekKey}
              onChange={e => setDeepseekKey(e.target.value)}
              placeholder="留空则保持现有配置"
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-emerald-500 focus:outline-none"
            />
          </label>

          <label className="flex items-center gap-2 text-xs text-slate-300">
            <input
              type="checkbox"
              checked={clearKey}
              onChange={e => setClearKey(e.target.checked)}
              className="h-4 w-4 rounded border-slate-600 bg-slate-950 accent-emerald-500"
            />
            清除本地保存的 DeepSeek Key（回退到系统环境变量）
          </label>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block text-xs text-slate-300">
              Codex CLI 路径（已检测：{settings.detected.codex ? '可用' : '未找到'}）
              <input
                value={codexPath}
                onChange={e => setCodexPath(e.target.value)}
                placeholder="留空自动检测"
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs font-mono text-white focus:border-emerald-500 focus:outline-none"
              />
            </label>
            <label className="block text-xs text-slate-300">
              Gemini / AGY CLI 路径（已检测：{settings.detected.gemini ? '可用' : '未找到'}）
              <input
                value={geminiPath}
                onChange={e => setGeminiPath(e.target.value)}
                placeholder="留空自动检测"
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs font-mono text-white focus:border-emerald-500 focus:outline-none"
              />
            </label>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block text-xs text-slate-300">
              并行任务最大并发槽位（1–4）
              <select
                value={maxConcurrency}
                onChange={e => setMaxConcurrency(Number(e.target.value))}
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-emerald-500 focus:outline-none"
              >
                <option value={1}>1（单槽严格串行 FIFO）</option>
                <option value={2}>2（双路并行）</option>
                <option value={3}>3（三路并行）</option>
                <option value={4}>4（四路最大并发）</option>
              </select>
            </label>
            <label className="block text-xs text-slate-300">
              单任务超时时间（1–120 分钟）
              <input
                type="number"
                min={1}
                max={120}
                value={timeoutMinutes}
                onChange={e => setTimeoutMinutes(Number(e.target.value))}
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-emerald-500 focus:outline-none"
                required
              />
            </label>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-700 px-4 py-2 text-sm text-slate-300 hover:bg-slate-800"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
            >
              {saving ? '保存中…' : '保存配置'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
