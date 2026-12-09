import {
  CacheDiagnostics,
  DEFAULT_REPORT_CACHE_TTL_MS,
} from "../../../shared/types/revenue";

export interface LruCacheOptions {
  maxEntries: number;
  maxBytes: number;
  maxEntryBytes?: number;
  defaultTtlMs?: number;
  nowFn?: () => number;
}

export interface CacheWriteOptions {
  ttlMs?: number;
  tags?: ReadonlyArray<string>;
}

export interface CacheLookupResult<T> {
  hit: boolean;
  value?: T;
  ageMs: number;
  remainingTtlMs: number;
}

interface StoredEntry {
  serialized: string;
  byteLength: number;
  cachedAt: number;
  expiresAt: number;
  tags: string[];
}

export class LruReportCache {
  private readonly entries = new Map<string, StoredEntry>();
  private readonly tagIndex = new Map<string, Set<string>>();
  private readonly maxEntries: number;
  private readonly maxBytes: number;
  private readonly maxEntryBytes: number;
  private readonly defaultTtlMs: number;
  private readonly nowFn: () => number;

  private currentBytes = 0;
  private hits = 0;
  private misses = 0;
  private evictions = 0;
  private expirations = 0;

  constructor(options: LruCacheOptions) {
    if (options.maxEntries < 1 || options.maxBytes < 1024) {
      throw new Error("Invalid LruReportCache capacity bounds");
    }
    this.maxEntries = options.maxEntries;
    this.maxBytes = options.maxBytes;
    this.maxEntryBytes = options.maxEntryBytes ?? Math.floor(options.maxBytes * 0.25);
    this.defaultTtlMs = options.defaultTtlMs ?? DEFAULT_REPORT_CACHE_TTL_MS;
    this.nowFn = options.nowFn ?? (() => Date.now());
  }

  public get<T>(key: string): CacheLookupResult<T> {
    const entry = this.entries.get(key);
    const now = this.nowFn();

    if (!entry) {
      this.misses += 1;
      return { hit: false, ageMs: 0, remainingTtlMs: 0 };
    }
    if (now >= entry.expiresAt) {
      this.removeEntry(key, true);
      this.misses += 1;
      return { hit: false, ageMs: 0, remainingTtlMs: 0 };
    }

    this.entries.delete(key);
    this.entries.set(key, entry);
    this.hits += 1;

    try {
      return {
        hit: true,
        value: JSON.parse(entry.serialized) as T,
        ageMs: Math.max(0, now - entry.cachedAt),
        remainingTtlMs: Math.max(0, entry.expiresAt - now),
      };
    } catch {
      this.removeEntry(key, false);
      this.misses += 1;
      return { hit: false, ageMs: 0, remainingTtlMs: 0 };
    }
  }

  public set<T>(key: string, value: T, options: CacheWriteOptions = {}): boolean {
    const serialized = JSON.stringify(value);
    if (typeof serialized !== "string") return false;

    const byteLength = Buffer.byteLength(serialized, "utf8");
    const ttlMs = options.ttlMs ?? this.defaultTtlMs;
    if (byteLength > this.maxEntryBytes || ttlMs <= 0) {
      this.removeEntry(key, false);
      return false;
    }

    const now = this.nowFn();
    if (this.entries.has(key)) this.removeEntry(key, false);

    const uniqueTags = Array.from(
      new Set((options.tags ?? []).map((t) => t.trim()).filter(Boolean))
    );
    this.entries.set(key, {
      serialized,
      byteLength,
      cachedAt: now,
      expiresAt: now + ttlMs,
      tags: uniqueTags,
    });
    this.currentBytes += byteLength;

    for (const tag of uniqueTags) {
      let bucket = this.tagIndex.get(tag);
      if (!bucket) {
        bucket = new Set<string>();
        this.tagIndex.set(tag, bucket);
      }
      bucket.add(key);
    }

    this.evictIfNeeded(now);
    return true;
  }

  public pruneExpired(): number {
    const now = this.nowFn();
    let pruned = 0;
    for (const [key, entry] of this.entries.entries()) {
      if (now >= entry.expiresAt && this.removeEntry(key, true)) pruned += 1;
    }
    return pruned;
  }

  public getDiagnostics(): CacheDiagnostics {
    const total = this.hits + this.misses;
    return {
      entries: this.entries.size,
      maxEntries: this.maxEntries,
      currentBytes: this.currentBytes,
      maxBytes: this.maxBytes,
      hits: this.hits,
      misses: this.misses,
      evictions: this.evictions,
      expirations: this.expirations,
      hitRatio: total === 0 ? 0 : Math.round((this.hits / total) * 10000) / 10000,
    };
  }

  private removeEntry(key: string, expired: boolean): boolean {
    const entry = this.entries.get(key);
    if (!entry) return false;

    this.entries.delete(key);
    this.currentBytes = Math.max(0, this.currentBytes - entry.byteLength);
    for (const tag of entry.tags) {
      const bucket = this.tagIndex.get(tag);
      if (!bucket) continue;
      bucket.delete(key);
      if (bucket.size === 0) this.tagIndex.delete(tag);
    }
    if (expired) this.expirations += 1;
    return true;
  }

  private evictIfNeeded(now: number): void {
    while (this.entries.size > this.maxEntries || this.currentBytes > this.maxBytes) {
      const oldestKey = this.entries.keys().next().value;
      if (oldestKey === undefined) break;
      const oldest = this.entries.get(oldestKey);
      const isExpired = oldest ? now >= oldest.expiresAt : false;
      this.removeEntry(oldestKey, isExpired);
      if (!isExpired) this.evictions += 1;
    }
  }
}
