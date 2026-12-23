import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { InboxPage } from "./inbox-page";

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }));
vi.mock("@/api/client", () => ({
  ApiError: class extends Error {},
  call: (run: () => unknown) => run(),
  client: { GET: api.get, POST: api.post, PUT: api.put },
}));

const doc = (id: string, title: string, more: object = {}) => ({
  id, title, status: "new", processing_state: "done", processing_error: "", page_count: 0, is_important: false, is_read: true,
  document_date: "2026-01-05", correspondent: { id: 1, name: "HUK-Coburg" }, document_type: null, folder: null, series: null, tags: [],
  ...more,
});
const NEW = [
  doc("a", "Versicherungsschein Kfz"),
  doc("b", "Beitragsrechnung Kfz 2026"),
  doc("c", "Handschriftliche Notiz"),
  doc("d", "Scan 4", { processing_state: "running" }),
  doc("e", "Scan 5", { processing_state: "failed", processing_error: "Not a PDF" }),
];
const filing = {
  enabled: true, planning: false, waiting: 0,
  groups: [{
    anchor_id: 7, anchor_path: "Privat / Versicherungen", new: ["Kfz"], named_by: "ai", reasons: [],
    documents: ["a", "b"].map((id) => ({ id, title: "", reason: `why ${id}`, folder_path: "" })),
  }],
};
const page = (items: object[]) => ({ items, total: items.length, page: 1, page_size: 100 });

let qc: QueryClient;
beforeEach(() => {
  api.get.mockReset().mockImplementation((path: string, o?: { params: { query: { status?: string[] } } }) => {
    if (path === "/api/v1/filing/inbox") return Promise.resolve(filing);
    if (path !== "/api/v1/documents") return Promise.resolve([]);
    return Promise.resolve(page(o?.params.query.status?.[0] === "todo" ? [doc("t", "Rechnung bezahlen", { status: "todo" })] : NEW));
  });
  api.post.mockReset().mockResolvedValue({ moved: 2, created: 1, dismissed: 0, updated: 1 });
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});
afterEach(() => { cleanup(); qc.clear(); });

async function show() {
  const view = render(<QueryClientProvider client={qc}><MemoryRouter><InboxPage /></MemoryRouter></QueryClientProvider>);
  await view.findByLabelText("New folder name");
  return view;
}
const decided = (body: object) =>
  waitFor(() => expect(api.post).toHaveBeenCalledWith("/api/v1/filing/inbox/decide", { body }));

it("shows every new document exactly once, and the todos beside them", async () => {
  const view = await show();
  for (const d of NEW) expect(view.getAllByRole("link", { name: d.title })).toHaveLength(1);
  expect(view.getByText("No folder yet")).toBeTruthy();
  expect(view.getByText("Not a PDF")).toBeTruthy();
  const todos = within(view.getByRole("region", { name: /Todos/ }));
  fireEvent.click(todos.getByRole("button", { name: "Mark Rechnung bezahlen done" }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith("/api/v1/documents/bulk", { body: { ids: ["t"], action: "status_done" } }));
});

it("confirms a pile with a renamed new folder", async () => {
  const view = await show();
  fireEvent.change(view.getByLabelText("New folder name"), { target: { value: "Auto" } });
  fireEvent.click(view.getByRole("button", { name: "Confirm these 2" }));
  await decided({ ids: ["a", "b"], action: "accept", status: "done", target: { anchor_id: 7, new: ["Auto"] } });
});

it("files one document and keeps it as a todo", async () => {  // [0] is the unreadable scan on top
  const view = await show();
  fireEvent.click(view.getAllByRole("button", { name: "Todo" })[1]);
  await decided({ ids: ["a"], action: "accept", status: "todo", target: undefined });
});

it("confirms everything that has a folder, and nothing else", async () => {
  const view = await show();
  fireEvent.click(view.getByRole("button", { name: "Confirm all (2)" }));
  await decided({ ids: ["a", "b"], action: "accept", status: "done" });
});
