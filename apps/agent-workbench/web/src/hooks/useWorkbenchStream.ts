import { useCallback, useEffect, useRef, useState } from 'react';
import { workbenchApi } from '../api/client';
import type {
  JobItem,
  RuntimeInfo,
  SseJobLogPayload,
  SseJobUpdatedPayload,
  WorkbenchState,
} from '../types/workbench';

export type StreamStatus = 'connecting' | 'connected' | 'reconnecting';

function mergeJobUpdate(prev: WorkbenchState, payload: SseJobUpdatedPayload): WorkbenchState {
  const { job: incoming, revision } = payload;
  const idx = prev.jobs.findIndex(j => j.id === incoming.id);
  if (idx === -1) {
    const fresh: JobItem = { ...incoming, revision, logs: [] };
    return { ...prev, jobs: [fresh, ...prev.jobs] };
  }
  const existing = prev.jobs[idx];
  if ((existing.revision ?? 0) > revision) return prev;
  const nextJobs = [...prev.jobs];
  nextJobs[idx] = { ...existing, ...incoming, revision, logs: existing.logs };
  return { ...prev, jobs: nextJobs };
}

function appendJobLog(
  prev: WorkbenchState,
  payload: SseJobLogPayload,
): { state: WorkbenchState; gap: boolean } {
  const idx = prev.jobs.findIndex(j => j.id === payload.jobId);
  if (idx === -1) return { state: prev, gap: true };
  const target = prev.jobs[idx];
  const lastSeq = target.logs.length > 0 ? target.logs[target.logs.length - 1].seq : 0;
  if (payload.entry.seq <= lastSeq) return { state: prev, gap: false };
  const gap = lastSeq > 0 && payload.entry.seq > lastSeq + 1;
  const nextLogs = [...target.logs, payload.entry];
  if (nextLogs.length > 400) nextLogs.splice(0, nextLogs.length - 400);
  const nextJobs = [...prev.jobs];
  nextJobs[idx] = { ...target, logs: nextLogs, nextLogSeq: payload.entry.seq };
  return { state: { ...prev, jobs: nextJobs }, gap };
}

export function useWorkbenchStream() {
  const [state, setState] = useState<WorkbenchState | null>(null);
  const [streamStatus, setStreamStatus] = useState<StreamStatus>('connecting');
  const [lastPingAt, setLastPingAt] = useState<string | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);

  const sourceRef = useRef<EventSource | null>(null);
  const retryRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const generationRef = useRef(0);
  const attemptRef = useRef(0);

  const clearTimers = useCallback(() => {
    if (retryRef.current) {
      clearTimeout(retryRef.current);
      retryRef.current = null;
    }
  }, []);

  const syncSnapshot = useCallback(async (gen: number) => {
    try {
      const fresh = await workbenchApi.getState();
      if (generationRef.current === gen) {
        setState(fresh);
        setStreamError(null);
      }
    } catch (err) {
      if (generationRef.current === gen) {
        setStreamError(err instanceof Error ? err.message : '状态同步失败');
      }
    }
  }, []);

  const connect = useCallback(() => {
    clearTimers();
    sourceRef.current?.close();
    const gen = ++generationRef.current;
    setStreamStatus(attemptRef.current === 0 ? 'connecting' : 'reconnecting');

    const es = new EventSource('/api/events');
    sourceRef.current = es;

    es.addEventListener('state', (evt: MessageEvent<string>) => {
      if (generationRef.current !== gen) return;
      try {
        const snapshot = JSON.parse(evt.data) as WorkbenchState;
        attemptRef.current = 0;
        setState(snapshot);
        setStreamStatus('connected');
        setStreamError(null);
      } catch {
        setStreamError('SSE 快照解析失败');
      }
    });

    es.addEventListener('job.updated', (evt: MessageEvent<string>) => {
      if (generationRef.current !== gen) return;
      try {
        const payload = JSON.parse(evt.data) as SseJobUpdatedPayload;
        setState(prev => (prev ? mergeJobUpdate(prev, payload) : prev));
      } catch {
        /* ignore malformed frame */
      }
    });

    es.addEventListener('job.log', (evt: MessageEvent<string>) => {
      if (generationRef.current !== gen) return;
      try {
        const payload = JSON.parse(evt.data) as SseJobLogPayload;
        let needsResync = false;
        setState(prev => {
          if (!prev) return prev;
          const res = appendJobLog(prev, payload);
          needsResync = res.gap;
          return res.state;
        });
        if (needsResync) void syncSnapshot(gen);
      } catch {
        /* ignore malformed frame */
      }
    });

    es.addEventListener('runtime.updated', (evt: MessageEvent<string>) => {
      if (generationRef.current !== gen) return;
      try {
        const runtime = JSON.parse(evt.data) as RuntimeInfo;
        setState(prev => (prev ? { ...prev, runtime } : prev));
      } catch {
        /* ignore malformed frame */
      }
    });

    es.addEventListener('ping', (evt: MessageEvent<string>) => {
      if (generationRef.current !== gen) return;
      try {
        const payload = JSON.parse(evt.data) as { at?: string };
        setLastPingAt(payload.at || new Date().toISOString());
      } catch {
        setLastPingAt(new Date().toISOString());
      }
    });

    es.onerror = () => {
      if (generationRef.current !== gen) return;
      es.close();
      sourceRef.current = null;
      setStreamStatus('reconnecting');
      const delay = Math.min(10000, 1000 * 2 ** Math.min(attemptRef.current, 4));
      attemptRef.current += 1;
      clearTimers();
      retryRef.current = setTimeout(() => {
        if (generationRef.current === gen) connect();
      }, delay);
    };
  }, [clearTimers, syncSnapshot]);

  useEffect(() => {
    connect();
    const onVisible = () => {
      if (document.visibilityState === 'visible' && !sourceRef.current) {
        attemptRef.current = 0;
        connect();
      }
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      generationRef.current += 1;
      clearTimers();
      sourceRef.current?.close();
      sourceRef.current = null;
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [clearTimers, connect]);

  const manualReconnect = useCallback(() => {
    attemptRef.current = 0;
    connect();
  }, [connect]);

  return { state, streamStatus, lastPingAt, streamError, manualReconnect };
}
