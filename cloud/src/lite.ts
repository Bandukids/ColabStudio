import {
  DurableObject,
  WorkflowEntrypoint,
  type WorkflowEvent,
  type WorkflowStep,
} from "cloudflare:workers";
import app from "./index";
import { generate } from "./workflow";
import { recover } from "./jobs";
import { now, type Env, type Statement, type Rows } from "./model";
import jobs from "../migrations/0001_jobs.sql";
import releases from "../migrations/0002_console.sql";
import hybrid from "../migrations/0003_hybrid.sql";

type Bindings = Omit<Env, "DB" | "RESULTS"> & { STUDIO: DurableObjectNamespace<StudioStore> };
type Query = { sql: string; values: SqlStorageValue[] };
const chunkSize = 256 * 1024;
const ttl = 86400;
const images = `CREATE TABLE IF NOT EXISTS image_chunks(
 object_key TEXT NOT NULL,part INTEGER NOT NULL, data BLOB NOT NULL, expires INTEGER NOT NULL,
 PRIMARY KEY(object_key,part));
 CREATE INDEX IF NOT EXISTS expires_at ON image_chunks(expires);`;

// The namespace is a private binding. No public endpoint accepts SQL or a key.
export class StudioStore extends DurableObject<Bindings> {
  constructor(ctx: DurableObjectState, env: Bindings) {
    super(ctx, env);
    const db = ctx.storage.sql;
    ctx.storage.transactionSync(() => {
      db.exec("CREATE TABLE IF NOT EXISTS studio_schema (version INTEGER PRIMARY KEY)");
      const version = Number(db.exec("SELECT COALESCE(MAX(version),0) v FROM studio_schema").one().v);
      [jobs, releases, hybrid, images].forEach((text, i) => {
        if (i < version) return;
        db.exec(text);
        db.exec("INSERT INTO studio_schema VALUES(?)", i + 1);
      });
    });
  }
  async execute(statements: Query[]) {
    const db = this.ctx.storage.sql;
    return this.ctx.storage.transactionSync(() =>
      statements.map(({ sql, values }) => {
        const cursor = db.exec(sql, ...values);
        const results = cursor.toArray();
        return {
          results,
          meta: { changes: cursor.rowsWritten ? Number(db.exec("SELECT changes() AS n").one().n) : 0 },
        };
      }),
    );
  }
  async saveImage(key: string, bytes: Uint8Array) {
    if (bytes.byteLength > 8 * 1024 * 1024) throw new Error("image_size");
    const sql = this.ctx.storage.sql;
    const expires = now() + ttl;
    this.ctx.storage.transactionSync(() => {
      sql.exec("DELETE FROM image_chunks WHERE object_key=?", key);
      for (let i = 0; i < bytes.byteLength; i += chunkSize) {
        sql.exec(
          "INSERT INTO image_chunks VALUES (?,?,?,?)",
          key,
          i / chunkSize,
          bytes.slice(i, i + chunkSize).buffer,
          expires,
        );
      }
    });
  }
  async getImage(key: string) {
    const chunks = this.ctx.storage.sql
      .exec<{
        data: ArrayBuffer;
      }>("SELECT data FROM image_chunks WHERE object_key=? AND expires>? ORDER BY part", key, now())
      .toArray();
    if (!chunks.length) return null;
    const size = chunks.reduce((n, c) => n + c.data.byteLength, 0);
    const bytes = new Uint8Array(size);
    let i = 0;
    for (const { data } of chunks) {
      bytes.set(new Uint8Array(data), i);
      i += data.byteLength;
    }
    return { size, body: bytes.buffer };
  }
  async expire() {
    this.ctx.storage.sql.exec(
      "DELETE FROM image_chunks WHERE rowid IN (SELECT rowid FROM image_chunks WHERE expires<=? LIMIT 128)",
      now(),
    );
  }
}

type Stub = DurableObjectStub<StudioStore>;
class Prepared implements Statement {
  constructor(
    private store: Stub,
    readonly query: Query,
  ) {}
  bind(...values: SqlStorageValue[]) {
    return new Prepared(this.store, { sql: this.query.sql, values });
  }
  async first<T>(column?: string) {
    const row = (await this.store.execute([this.query]))[0].results[0];
    return ((column ? row?.[column] : row) as T) ?? null;
  }
  async all<T>() {
    return (await this.store.execute([this.query]))[0] as Rows<T>;
  }
  run() {
    return this.all<unknown>();
  }
}
function adapt(bindings: Bindings): Env {
  const store = bindings.STUDIO.getByName("studio-v1");
  return {
    ...bindings,
    DB: {
      prepare: (sql) => new Prepared(store, { sql, values: [] }),
      async batch<T>(statements: Statement[]) {
        const queries = statements.map((s) => {
          if (!(s instanceof Prepared)) throw new Error("invalid_statement");
          return s.query;
        });
        return (await store.execute(queries)) as Rows<T>[];
      },
    },
    RESULTS: { put: (key, bytes) => store.saveImage(key, bytes), get: (key) => store.getImage(key) },
  };
}
export class GenerateImage extends WorkflowEntrypoint<Bindings, { jobId: string }> {
  run(event: WorkflowEvent<{ jobId: string }>, step: WorkflowStep) {
    return generate(adapt(this.env), event, step);
  }
}
export default {
  fetch(request, env, ctx) {
    return app.fetch(request, adapt(env), ctx);
  },
  async scheduled(_event, env) {
    await env.STUDIO.getByName("studio-v1").expire();
    await recover(adapt(env));
  },
} satisfies ExportedHandler<Bindings>;
