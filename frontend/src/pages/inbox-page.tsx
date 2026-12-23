import { AlertCircle, Check, Circle, CircleDot, FolderInput, Inbox, ListChecks, Loader2, MoreHorizontal, Star } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { type DocumentListItem, useBulkAction, useDocuments } from "@/api/queries";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown";
import { EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui/misc";
import { BulkBar, Thumbnail } from "@/features/documents/document-row";
import { MoveToFolderDialog } from "@/features/folders/folder-ui";
import { type FilingGroup, type FilingStatus, useDecideFiling, useInboxFiling } from "@/features/folders/inbox-filing";
import { cn, formatDate } from "@/lib/utils";

const PAGE = 100; // the newest ones; confirming them brings up the rest

/**
 * Everything that waits for the user: new documents, each once, in the pile of the folder
 * DocNest would file it in, and the todos beside them.
 */
export function InboxPage() {
  const navigate = useNavigate();
  const inbox = useDocuments({ status: ["new"], sort: "-uploaded", page_size: PAGE }, { refetchInterval: 10_000 });
  const filing = useInboxFiling();
  const decide = useDecideFiling();
  const [selected, setSelected] = useState<string[]>([]);

  const docs = inbox.data?.items ?? [];
  const total = inbox.data?.total ?? 0;
  const byId = new Map(docs.map((d) => [d.id, d]));
  const piles = (filing.data?.groups ?? [])
    .map((group) => ({ group, docs: group.documents.flatMap((d) => byId.get(d.id) ?? []) }))
    .filter((p) => p.docs.length > 0);
  const suggested = new Set(piles.flatMap((p) => p.docs.map((d) => d.id)));
  const rest = docs.filter((d) => !suggested.has(d.id));
  const failed = rest.filter((d) => d.processing_state === "failed");
  const reading = rest.filter((d) => d.processing_state === "pending" || d.processing_state === "running");
  const open = rest.filter((d) => d.processing_state === "done");
  const ready = piles.flatMap((p) => p.docs);

  const rowProps = (d: DocumentListItem) => ({
    doc: d,
    selected: selected.includes(d.id),
    onSelect: (on: boolean) => setSelected((s) => (on ? [...s, d.id] : s.filter((x) => x !== d.id))),
  });

  return (
    <>
      <PageHeader
        title="Inbox"
        description={total > 0 ? `${total} new document${total === 1 ? "" : "s"} to confirm` : undefined}
        actions={
          docs.length > 0 && (
            <>
              <Button variant="outline" onClick={() => navigate("/inbox/review")}>
                <ListChecks /> Review one by one
              </Button>
              {ready.length > 0 && (
                <Button
                  disabled={decide.isPending}
                  onClick={() => decide.mutate({ ids: ready.map((d) => d.id), action: "accept", status: "done", previous: ready })}
                >
                  <Check /> Confirm all ({ready.length})
                </Button>
              )}
            </>
          )
        }
      />
      <div className="flex flex-col gap-8 xl:flex-row">
        <div className="xl:order-2 xl:w-80 xl:shrink-0">
          <Todos />
        </div>
        <div className="min-w-0 flex-1">
          <BulkBar ids={selected} onClear={() => setSelected([])} />
          <ErrorNote error={inbox.error} />
          {inbox.isPending ? (
            <Spinner />
          ) : docs.length === 0 ? (
            !inbox.error && (
              <EmptyState icon={<Inbox />} title="Nothing to confirm">
                New scans, emails and uploads appear here with a suggested folder.
              </EmptyState>
            )
          ) : (
            <div className="flex flex-col gap-6">
              {failed.length > 0 && (
                <Pile tab={<><AlertCircle className="size-4" /> Could not be read</>} tone="danger">
                  {failed.map((d) => (
                    <Row key={d.id} {...rowProps(d)} note={d.processing_error} />
                  ))}
                </Pile>
              )}
              {piles.map((p) => (
                <SuggestedPile key={`${p.group.anchor_id}:${p.group.new.join("/")}`} group={p.group} docs={p.docs} rowProps={rowProps} />
              ))}
              {open.length > 0 && (
                <Pile
                  tab="No folder yet"
                  tone="plain"
                  action={
                    filing.data?.planning ? (
                      <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                        <Loader2 className="size-3.5 animate-spin" /> Looking for the right folder
                      </span>
                    ) : filing.data && !filing.data.enabled ? (
                      <Link to="/settings?tab=filing" className="text-xs text-muted-foreground underline">
                        Folder suggestions are off
                      </Link>
                    ) : null
                  }
                >
                  {open.map((d) => (
                    <Row key={d.id} {...rowProps(d)} />
                  ))}
                </Pile>
              )}
              {reading.length > 0 && (
                <Pile tab={<><Loader2 className="size-4 animate-spin" /> Being read</>} tone="plain">
                  {reading.map((d) => (
                    <Row key={d.id} {...rowProps(d)} busy />
                  ))}
                </Pile>
              )}
              {total > docs.length && (
                <p className="text-sm text-muted-foreground">
                  These are the {docs.length} newest of {total}. The others follow as you confirm.
                </p>
              )}
            </div>
          )}
        </div>
      </div>
    </>
  );
}

const TAB = {
  folder: "border-tab-border bg-tab text-tab-foreground",
  plain: "border-border bg-muted text-foreground",
  danger: "border-destructive/40 bg-destructive/10 text-destructive",
};

/** Documents under one index tab. */
function Pile({ tab, tone, action, children }: { tab: ReactNode; tone: keyof typeof TAB; action?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <div className="flex items-end justify-between gap-3">
        <h2
          className={cn(
            "relative z-[1] -mb-px ml-3 flex min-h-9 min-w-0 flex-wrap items-center gap-1.5 rounded-t-md border border-b-0 px-3 py-1.5 text-sm font-semibold",
            TAB[tone],
          )}
        >
          {tab}
        </h2>
        {action && <div className="shrink-0 pb-1.5">{action}</div>}
      </div>
      <div className={cn("divide-y overflow-hidden rounded-md border bg-card", tone === "folder" && "border-t-tab-border")}>{children}</div>
    </section>
  );
}

function SuggestedPile({
  group,
  docs,
  rowProps,
}: {
  group: FilingGroup;
  docs: DocumentListItem[];
  rowProps: (d: DocumentListItem) => { doc: DocumentListItem; selected: boolean; onSelect: (on: boolean) => void };
}) {
  const decide = useDecideFiling();
  const [names, setNames] = useState(group.new);
  const key = group.new.join("/");
  // eslint-disable-next-line react-hooks/exhaustive-deps -- every poll brings a new, equal array
  useEffect(() => setNames(group.new), [key]);
  const clean = names.map((n) => n.trim());
  const target = clean.join("/") !== key ? { anchor_id: group.anchor_id, new: clean } : undefined;
  const invalid = clean.some((n) => !n);
  const confirm = (which: DocumentListItem[], status: FilingStatus) =>
    decide.mutate({ ids: which.map((d) => d.id), action: "accept", status, target, previous: which });
  const reason = new Map(group.documents.map((d) => [d.id, d.reason]));

  return (
    <Pile
      tone="folder"
      tab={
        <>
          {group.anchor_path && <span>{group.anchor_path.replaceAll(" / ", " › ")}</span>}
          {names.map((name, i) => (
            // Path segments have no identity of their own: the position is the key.
            <span key={i} className="flex items-center gap-1.5">
              {(group.anchor_path || i > 0) && <span>›</span>}
              <input
                value={name}
                onChange={(e) => setNames((all) => all.map((n, j) => (j === i ? e.target.value : n)))}
                size={Math.max(4, Math.min(name.length, 28))} // where field-sizing is not supported
                aria-label="New folder name"
                title="A new folder. Click to rename it."
                className="field-sizing-content max-w-60 min-w-8 rounded-sm border-b border-dashed border-current bg-transparent px-0.5 focus-visible:outline-2 focus-visible:outline-ring"
              />
            </span>
          ))}
          {names.length > 0 && <span className="text-xs font-normal">new folder</span>}
        </>
      }
      action={
        docs.length > 1 && (
          <Button size="sm" variant="outline" disabled={decide.isPending || invalid} onClick={() => confirm(docs, "done")}>
            <Check /> Confirm these {docs.length}
          </Button>
        )
      }
    >
      {docs.map((d) => (
        <Row
          key={d.id}
          {...rowProps(d)}
          note={reason.get(d.id)}
          disabled={decide.isPending || invalid}
          onConfirm={(status) => confirm([d], status)}
        />
      ))}
    </Pile>
  );
}

function Row({
  doc,
  selected,
  onSelect,
  note,
  busy = false,
  disabled = false,
  onConfirm,
}: {
  doc: DocumentListItem;
  selected: boolean;
  onSelect: (on: boolean) => void;
  note?: string;
  busy?: boolean;
  disabled?: boolean;
  /** File it where its pile says. Without it, the row asks for a folder. */
  onConfirm?: (status: FilingStatus) => void;
}) {
  const bulk = useBulkAction();
  const decide = useDecideFiling();
  const [picking, setPicking] = useState(false);
  const mark = (action: Parameters<typeof bulk.mutate>[0]["action"]) => bulk.mutate({ ids: [doc.id], action });
  const facts = [doc.correspondent?.name, doc.document_type?.name, doc.document_date && formatDate(doc.document_date)];

  return (
    <div className={cn("flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5", selected && "bg-accent")}>
      <Checkbox checked={selected} onCheckedChange={(v) => onSelect(v === true)} aria-label={`Select ${doc.title}`} />
      <Link to={`/documents/${doc.id}`} className="shrink-0" tabIndex={-1} aria-hidden>
        <Thumbnail doc={doc} className="h-14 w-10" />
      </Link>
      <div className="min-w-0 flex-1 basis-52">
        <div className="flex items-center gap-1.5">
          <Link to={`/documents/${doc.id}`} className="truncate font-medium hover:underline" title={doc.title}>
            {doc.title}
          </Link>
          {doc.is_important && <Star className="size-4 shrink-0 fill-amber-400 text-amber-400" aria-label="Important" />}
        </div>
        <p className="truncate text-sm text-muted-foreground">{facts.filter(Boolean).join(", ")}</p>
        {note && (
          <p className="truncate text-xs text-muted-foreground" title={note}>
            {note}
          </p>
        )}
      </div>
      {!busy && (
        <div className="ml-auto flex items-center gap-1">
          {onConfirm ? (
            <Button size="sm" variant="outline" disabled={disabled} onClick={() => onConfirm("done")} title="File it in this folder">
              <Check /> Confirm
            </Button>
          ) : (
            <Button size="sm" variant="outline" onClick={() => setPicking(true)}>
              <FolderInput /> Choose folder
            </Button>
          )}
          <Button
            size="sm"
            variant="ghost"
            disabled={disabled}
            title={onConfirm ? "File it in this folder and keep it as a todo" : "Keep it as a todo"}
            onClick={() => (onConfirm ? onConfirm("todo") : mark("status_todo"))}
          >
            Todo
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" title="More">
                <MoreHorizontal />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              {onConfirm && <DropdownMenuItem onSelect={() => setPicking(true)}>Another folder…</DropdownMenuItem>}
              <DropdownMenuItem onSelect={() => mark("status_done")}>
                Done, leave it {doc.folder ? `in ${doc.folder.name}` : "without a folder"}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => mark(doc.is_important ? "unimportant" : "important")}>
                {doc.is_important ? "Not important" : "Important"}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      )}
      <MoveToFolderDialog
        ids={[doc.id]}
        open={picking}
        onOpenChange={setPicking}
        onPick={(folderId) =>
          folderId === null
            ? mark("status_done")
            : decide.mutate({
                ids: [doc.id],
                action: "accept",
                status: "done",
                target: { anchor_id: folderId, new: [] },
                previous: [doc],
              })
        }
      />
    </div>
  );
}

const TODOS_SHOWN = 5;

/** The todos, always in view: beside the new documents, above them on a narrow screen. */
function Todos() {
  const todos = useDocuments({ status: ["todo"], sort: "-date", page_size: 100 });
  const bulk = useBulkAction();
  const [all, setAll] = useState(false);
  const items = [...(todos.data?.items ?? [])].sort((a, b) => Number(b.is_important) - Number(a.is_important));
  const total = todos.data?.total ?? 0;
  const done = (d: DocumentListItem) => bulk.mutate({ ids: [d.id], action: "status_done" });

  return (
    <section aria-labelledby="todos">
      <h2 id="todos" className="mb-2 flex items-baseline gap-2 font-semibold">
        Todos {total > 0 && <span className="text-sm font-normal text-muted-foreground">{total}</span>}
      </h2>
      <ErrorNote error={todos.error} />
      {todos.data && items.length === 0 && (
        <p className="text-sm text-muted-foreground">
          Nothing to do. Choose “Todo” on a document you still have to pay, answer or sign.
        </p>
      )}
      {items.length > 0 && (
        <ul className="divide-y border-y">
          {items.map((d, i) => (
            <li key={d.id} className={cn("flex items-start gap-2 py-2", !all && i >= TODOS_SHOWN && "hidden xl:flex")}>
              <button
                type="button"
                onClick={() => done(d)}
                disabled={bulk.isPending}
                aria-label={`Mark ${d.title} done`}
                title="Done"
                className="group/tick mt-0.5 shrink-0 cursor-pointer rounded-full text-muted-foreground hover:text-primary focus-visible:outline-2 focus-visible:outline-ring"
              >
                <Circle className="size-5 group-hover/tick:hidden" />
                <CircleDot className="hidden size-5 group-hover/tick:block" />
              </button>
              <div className="min-w-0 flex-1">
                <Link to={`/documents/${d.id}`} className="line-clamp-2 text-sm font-medium leading-snug hover:underline">
                  {d.title}
                </Link>
                <p className="truncate text-xs text-muted-foreground">
                  {[d.correspondent?.name, d.document_date && formatDate(d.document_date)].filter(Boolean).join(", ")}
                </p>
              </div>
              {d.is_important && <Star className="mt-0.5 size-4 shrink-0 fill-amber-400 text-amber-400" aria-label="Important" />}
            </li>
          ))}
        </ul>
      )}
      {!all && items.length > TODOS_SHOWN && (
        <Button variant="link" size="sm" className="px-0 xl:hidden" onClick={() => setAll(true)}>
          Show all {items.length}
        </Button>
      )}
      {total > items.length && (
        <Link to="/documents?status=todo" className="mt-2 block text-sm text-primary hover:underline">
          All {total} todos
        </Link>
      )}
    </section>
  );
}
