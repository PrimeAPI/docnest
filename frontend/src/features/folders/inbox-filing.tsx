import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronRight, FolderInput, FolderPlus } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { call, client, type Schemas } from "@/api/client";
import { type DocumentDetail, type DocumentListItem, useInvalidateDocuments } from "@/api/queries";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label, Textarea } from "@/components/ui/input";
import { ErrorNote, Spinner } from "@/components/ui/misc";
import { MoveToFolderDialog } from "@/features/folders/folder-ui";

export type FilingGroup = Schemas["InboxFilingGroupOut"];
export type FilingStatus = "done" | "todo";
type Target = { anchor_id: number | null; new: string[] };

const inboxFilingKey = ["inbox-filing"] as const;

export function useInboxFiling() {
  return useQuery({
    queryKey: inboxFilingKey,
    queryFn: () => call(() => client.GET("/api/v1/filing/inbox")),
    refetchInterval: (query) => {
      const data = query.state.data;
      return data?.enabled && (data.planning || data.waiting) ? 5_000 : 15_000;
    },
  });
}

type Decision = {
  ids: string[];
  action: "accept" | "dismiss";
  target?: Target;
  /** Also set it: "done" takes the documents out of the inbox. */
  status?: FilingStatus;
  /** The documents as they were, to offer Undo. */
  previous?: Pick<DocumentListItem, "id" | "status" | "folder">[];
};

/** Confirm suggestions (move, creating folders) or dismiss them. */
export function useDecideFiling() {
  const qc = useQueryClient();
  const invalidate = useInvalidateDocuments();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: inboxFilingKey });
    invalidate();
  };
  const undo = async (previous: NonNullable<Decision["previous"]>) => {
    const bulk = (body: Schemas["BulkAction"]) => call(() => client.POST("/api/v1/documents/bulk", { body }));
    try {
      for (const folderId of new Set(previous.map((d) => d.folder?.id ?? null))) {
        const ids = previous.filter((d) => (d.folder?.id ?? null) === folderId).map((d) => d.id);
        await bulk({ ids, action: "move", folder_id: folderId });
      }
      for (const status of new Set(previous.map((d) => d.status))) {
        const ids = previous.filter((d) => d.status === status).map((d) => d.id);
        await bulk({ ids, action: `status_${status}` as Schemas["BulkAction"]["action"] });
      }
      const ids = previous.filter((d) => d.status === "new").map((d) => d.id);
      if (ids.length) await call(() => client.POST("/api/v1/filing/inbox/decide", { body: { ids, action: "reopen" } }));
    } catch (e) {
      toast.error((e as Error).message);
    }
    refresh();
  };
  return useMutation({
    mutationFn: ({ previous: _, ...body }: Decision) => call(() => client.POST("/api/v1/filing/inbox/decide", { body })),
    onSuccess: (r, { action, ids, previous }) => {
      if (action === "accept") {
        const made = r.created ? `, ${r.created} new folder${r.created === 1 ? "" : "s"}` : "";
        toast.success(`Filed ${ids.length} document${ids.length === 1 ? "" : "s"}${made}`, {
          action: previous && { label: "Undo", onClick: () => void undo(previous) },
        });
      }
      refresh();
    },
    onError: (err) => toast.error((err as Error).message),
  });
}

/** "Privat › Versicherungen › Kfz (new)": where a suggestion files a document. */
export function FilingTarget({ anchorPath, names }: { anchorPath: string; names: string[] }) {
  const existing = anchorPath ? anchorPath.split(" / ") : [];
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-1">
      {names.length ? (
        <FolderPlus className="size-4 shrink-0 opacity-70" />
      ) : (
        <FolderInput className="size-4 shrink-0 opacity-70" />
      )}
      {[...existing, ...names].map((name, i) => (
        // Path segments have no identity of their own: the position is the key.
        <span key={i} className="flex min-w-0 items-center gap-1">
          {i > 0 && <ChevronRight className="size-3.5 shrink-0 opacity-70" />}
          <span className={i >= existing.length ? "font-medium" : ""}>{name}</span>
          {i >= existing.length && <Badge variant="success">new</Badge>}
        </span>
      ))}
    </span>
  );
}

/** What DocNest does with new documents on its own (Settings → Filing). */
export function FilingSettingsCard() {
  const qc = useQueryClient();
  const filing = useInboxFiling();
  const preferences = useQuery({
    queryKey: ["filing-preferences"],
    queryFn: () => call(() => client.GET("/api/v1/filing/preferences")),
  });
  const onError = (e: Error) => toast.error(e.message);
  const enable = useMutation({
    mutationFn: (enabled: boolean) => call(() => client.PUT("/api/v1/filing/inbox/settings", { body: { enabled } })),
    onSuccess: (data) => qc.setQueryData(inboxFilingKey, data),
    onError,
  });
  const planNow = useMutation({
    mutationFn: () => call(() => client.POST("/api/v1/filing/inbox/plan")),
    onSuccess: (data) => qc.setQueryData(inboxFilingKey, data),
    onError,
  });
  const save = useMutation({
    mutationFn: (body: Schemas["FilingOptionsOut"]) => call(() => client.PUT("/api/v1/filing/preferences", { body })),
    onSuccess: (data) => {
      qc.setQueryData(["filing-preferences"], data);
      toast.success("Saved");
    },
    onError,
  });
  const [instructions, setInstructions] = useState<string | null>(null);
  const data = filing.data;
  const options = preferences.data;
  if (filing.error || preferences.error) return <ErrorNote error={filing.error ?? preferences.error} />;
  if (!data || !options) return <Spinner />;
  const text = instructions ?? options.instructions;
  const changed = text.trim() !== options.instructions;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Filing new documents</CardTitle>
        <CardDescription>
          DocNest looks at how you filed similar documents and suggests a folder. Nothing moves until you confirm it in
          the inbox.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex max-w-xl flex-col gap-4">
        <Switch
          label="Suggest a folder for every new document"
          checked={data.enabled}
          onChange={(v) => enable.mutate(v)}
        />
        <Switch
          label="Suggest new folders when none fits"
          checked={options.new_folders}
          onChange={(v) => save.mutate({ ...options, new_folders: v })}
        />
        <Switch
          label="Sort recurring documents into a folder per year"
          checked={options.year_folders}
          onChange={(v) => save.mutate({ ...options, year_folders: v })}
        />
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="filing-instructions">Your own rules</Label>
          <Textarea
            id="filing-instructions"
            value={text}
            maxLength={300}
            placeholder="Stadtwerke nach Wohnung/Nebenkosten"
            onChange={(e) => setInstructions(e.target.value)}
          />
          <p className="text-xs text-muted-foreground">
            Name a sender or kind of document and its folder. They come before everything else and need an AI model.
          </p>
          <Button
            className="self-start"
            size="sm"
            disabled={!changed || save.isPending}
            onClick={() => save.mutate({ ...options, instructions: text.trim() }, { onSuccess: () => setInstructions(null) })}
          >
            Save rules
          </Button>
        </div>
        {data.enabled && data.waiting > 0 && !data.planning && (
          <Button className="self-start" size="sm" variant="outline" disabled={planNow.isPending} onClick={() => planNow.mutate()}>
            Suggest folders for {data.waiting} document{data.waiting === 1 ? "" : "s"} in the inbox
          </Button>
        )}
      </CardContent>
    </Card>
  );
}

function Switch({ label, checked, onChange }: { label: string; checked: boolean; onChange: (on: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center gap-2 text-sm">
      <Checkbox checked={checked} onCheckedChange={(v) => onChange(v === true)} /> {label}
    </label>
  );
}

/** On a document: its suggested folder, to confirm or change. */
export function FilingSuggestionCard({ doc }: { doc: DocumentDetail }) {
  const decide = useDecideFiling();
  const [picking, setPicking] = useState(false);
  const s = doc.filing_suggestion;
  if (!s) return null;
  // A new document leaves the inbox with it; a todo stays one.
  const status = doc.status === "new" ? "done" : undefined;
  return (
    <div className="mb-4 rounded-md border border-tab-border bg-tab p-3 text-sm text-tab-foreground">
      <FilingTarget anchorPath={s.anchor_path} names={s.new} />
      {s.reason && <p className="mt-1 text-xs">{s.reason}</p>}
      <div className="mt-2 flex gap-2">
        <Button
          size="sm"
          disabled={decide.isPending}
          onClick={() => decide.mutate({ ids: [doc.id], action: "accept", status, previous: [doc] })}
        >
          <Check /> Confirm
        </Button>
        <Button size="sm" variant="outline" className="text-foreground" onClick={() => setPicking(true)}>
          Another folder…
        </Button>
        <Button size="sm" variant="ghost" disabled={decide.isPending} onClick={() => decide.mutate({ ids: [doc.id], action: "dismiss" })}>
          Dismiss
        </Button>
      </div>
      <MoveToFolderDialog
        ids={[doc.id]}
        open={picking}
        onOpenChange={setPicking}
        onPick={(folderId) =>
          decide.mutate(
            folderId === null
              ? { ids: [doc.id], action: "dismiss" }
              : { ids: [doc.id], action: "accept", status, target: { anchor_id: folderId, new: [] }, previous: [doc] },
          )
        }
      />
    </div>
  );
}
