"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { createApiClient, type components } from "@forgeloop/schemas";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { RequireSignedIn, useApiAuth } from "@/lib/auth";

type Workspace = components["schemas"]["WorkspaceOut"];

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

function WorkspaceRow({
  workspace,
  onRename,
  onDelete,
}: {
  workspace: Workspace;
  onRename: (id: string, name: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(workspace.name);
  const [busy, setBusy] = useState(false);

  const submitRename = async () => {
    const name = draft.trim();
    if (!name || name === workspace.name) {
      setEditing(false);
      setDraft(workspace.name);
      return;
    }
    setBusy(true);
    try {
      await onRename(workspace.id, name);
      setEditing(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="flex items-center gap-3 border-b py-3 last:border-b-0">
      {editing ? (
        <form
          className="flex flex-1 items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void submitRename();
          }}
        >
          <Input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            maxLength={100}
            autoFocus
            disabled={busy}
            aria-label="Workspace name"
          />
          <Button type="submit" disabled={busy}>
            Save
          </Button>
          <Button
            type="button"
            variant="ghost"
            disabled={busy}
            onClick={() => {
              setEditing(false);
              setDraft(workspace.name);
            }}
          >
            Cancel
          </Button>
        </form>
      ) : (
        <>
          <div className="flex-1">
            <p className="text-sm font-medium">{workspace.name}</p>
            <p className="text-muted-foreground text-xs">
              mode: {workspace.mode} · created{" "}
              {new Date(workspace.created_at).toLocaleDateString()}
            </p>
          </div>
          <Link
            href={`/workspaces/${workspace.id}/harness`}
            className="inline-flex h-9 items-center rounded-md border px-3 text-sm font-medium hover:bg-accent hover:text-accent-foreground"
          >
            Harness
          </Link>
          <Link
            href={`/workspaces/${workspace.id}/traces`}
            className="inline-flex h-9 items-center rounded-md border px-3 text-sm font-medium hover:bg-accent hover:text-accent-foreground"
          >
            Traces
          </Link>
          <Link
            href={`/workspaces/${workspace.id}/evaluation`}
            className="inline-flex h-9 items-center rounded-md border px-3 text-sm font-medium hover:bg-accent hover:text-accent-foreground"
          >
            Evaluation
          </Link>
          <Link
            href={`/workspaces/${workspace.id}/evolution`}
            className="inline-flex h-9 items-center rounded-md border px-3 text-sm font-medium hover:bg-accent hover:text-accent-foreground"
          >
            Evolution
          </Link>
          <Link
            href={`/workspaces/${workspace.id}/loop`}
            className="inline-flex h-9 items-center rounded-md border px-3 text-sm font-medium hover:bg-accent hover:text-accent-foreground"
          >
            Loop
          </Link>
          <Link
            href={`/workspaces/${workspace.id}/keys`}
            className="inline-flex h-9 items-center rounded-md border px-3 text-sm font-medium hover:bg-accent hover:text-accent-foreground"
          >
            Keys
          </Link>
          <Button variant="outline" onClick={() => setEditing(true)}>
            Rename
          </Button>
          <Button
            variant="destructive"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await onDelete(workspace.id);
              } finally {
                setBusy(false);
              }
            }}
          >
            Delete
          </Button>
        </>
      )}
    </li>
  );
}

function WorkspacesPanel() {
  const { getHeaders } = useApiAuth();
  const [workspaces, setWorkspaces] = useState<Workspace[] | null>(null);
  const [newName, setNewName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const { data, response } = await api.GET("/workspaces", {
        headers: await getHeaders(),
      });
      if (!data) {
        setError(`API returned ${response.status} while listing workspaces`);
        return;
      }
      setWorkspaces(data);
      setError(null);
    } catch {
      setError("API unreachable — is `make dev` running?");
    }
  }, [getHeaders]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const create = async () => {
    const name = newName.trim();
    if (!name) return;
    setCreating(true);
    try {
      const { response } = await api.POST("/workspaces", {
        headers: await getHeaders(),
        body: { name, mode: "docs_qa" },
      });
      if (!response.ok) {
        setError(`Create failed with ${response.status}`);
        return;
      }
      setNewName("");
      await refresh();
    } finally {
      setCreating(false);
    }
  };

  const rename = async (id: string, name: string) => {
    await api.PATCH("/workspaces/{workspace_id}", {
      params: { path: { workspace_id: id } },
      headers: await getHeaders(),
      body: { name },
    });
    await refresh();
  };

  const remove = async (id: string) => {
    await api.DELETE("/workspaces/{workspace_id}", {
      params: { path: { workspace_id: id } },
      headers: await getHeaders(),
    });
    await refresh();
  };

  return (
    <Card className="w-full max-w-2xl">
      <CardHeader>
        <CardTitle className="text-lg">Workspaces</CardTitle>
        <CardDescription>
          Each workspace is a tenant-scoped RAG space with its own evolving
          harness. Create, rename, or delete them here.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="mb-4 flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void create();
          }}
        >
          <Input
            placeholder="New workspace name"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            maxLength={100}
            disabled={creating}
          />
          <Button type="submit" disabled={creating || !newName.trim()}>
            Create
          </Button>
        </form>

        {error ? (
          <p className="text-destructive text-sm">{error}</p>
        ) : workspaces === null ? (
          <p className="text-muted-foreground text-sm">Loading…</p>
        ) : workspaces.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            No workspaces yet — create the first one above.
          </p>
        ) : (
          <ul>
            {workspaces.map((w) => (
              <WorkspaceRow
                key={w.id}
                workspace={w}
                onRename={rename}
                onDelete={remove}
              />
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export default function WorkspacesPage() {
  return (
    <main className="flex min-h-screen justify-center p-8 pt-16">
      <RequireSignedIn>
        <WorkspacesPanel />
      </RequireSignedIn>
    </main>
  );
}
