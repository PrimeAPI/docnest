import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import QRCode from "qrcode";
import { CheckCircle2, Plus, Smartphone, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { call, client, type Schemas } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState, ErrorNote, Spinner } from "@/components/ui/misc";
import { formatDateTime } from "@/lib/utils";

const KEY = ["mobile-devices"] as const;

export function Phones() {
  const qc = useQueryClient();
  const devices = useQuery({ queryKey: KEY, queryFn: () => call(() => client.GET("/api/v1/mobile/devices")) });
  const [pairing, setPairing] = useState(false);
  const action = useMutation({
    mutationFn: async ({ id, kind }: { id: number; kind: "revoke" | "delete" }) => {
      const path = { params: { path: { device_id: id } } };
      if (kind === "revoke") await call(() => client.POST("/api/v1/mobile/devices/{device_id}/revoke", path));
      else await call(() => client.DELETE("/api/v1/mobile/devices/{device_id}", path));
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
    onError: (e) => toast.error(e.message),
  });

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-2xl text-sm text-muted-foreground">
          The DocNest Android app shows your inbox, todos and folders on the go. A paired phone can read and file
          documents and upload new ones. It cannot change settings or delete anything, and it stores no documents.
          Phones unused for 30 days are signed out. Changing your password signs out all phones.
        </p>
        <Button onClick={() => setPairing(true)}>
          <Plus /> Pair a phone
        </Button>
      </div>
      {devices.isPending ? (
        <Spinner />
      ) : !devices.data?.length ? (
        <EmptyState icon={<Smartphone />} title="No phones yet">
          Install the DocNest app (the APK from the GitHub release) and pair it here.
        </EmptyState>
      ) : (
        <Card className="divide-y">
          {devices.data.map((d) => (
            <div key={d.id} className="flex flex-wrap items-center gap-3 px-4 py-3 text-sm">
              <Smartphone className="size-4" />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 font-medium">
                  {d.name}
                  {d.active ? (
                    <Badge variant="success">Active</Badge>
                  ) : d.revoked_at ? (
                    <Badge variant="danger">Signed out</Badge>
                  ) : (
                    <Badge variant="warning">Expired</Badge>
                  )}
                </div>
                <div className="text-xs text-muted-foreground">
                  Paired {formatDateTime(d.created_at)} · last used{" "}
                  {d.last_used_at ? `${formatDateTime(d.last_used_at)} from ${d.last_used_ip}` : "never"}
                </div>
              </div>
              {d.active && (
                <Button size="sm" variant="outline" onClick={() => action.mutate({ id: d.id, kind: "revoke" })}>
                  Sign out
                </Button>
              )}
              <Button
                size="icon-sm"
                variant="ghost"
                title="Remove"
                onClick={() => confirm(`Remove “${d.name}”?`) && action.mutate({ id: d.id, kind: "delete" })}
              >
                <Trash2 />
              </Button>
            </div>
          ))}
        </Card>
      )}
      {pairing && (
        <PairDialog
          onClose={() => {
            setPairing(false);
            qc.invalidateQueries({ queryKey: KEY });
          }}
        />
      )}
    </div>
  );
}

function PairDialog({ onClose }: { onClose: () => void }) {
  const [pairing, setPairing] = useState<Schemas["PairingOut"] | null>(null);
  const [qr, setQr] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [now, setNow] = useState(Date.now());

  const start = () => {
    setError(null);
    setPairing(null);
    call(() => client.POST("/api/v1/mobile/pairing"))
      .then(async (p) => {
        setPairing(p);
        setQr(await QRCode.toDataURL(p.link, { margin: 1, width: 240 }));
      })
      .catch(setError);
  };
  useEffect(start, []);
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);

  const state = useQuery({
    queryKey: ["mobile-pairing", pairing?.id],
    queryFn: () =>
      call(() => client.GET("/api/v1/mobile/pairing/{pairing_id}", { params: { path: { pairing_id: pairing!.id } } })),
    enabled: pairing !== null,
    refetchInterval: (q) => (q.state.data?.paired || q.state.data?.expired ? false : 2000),
  });
  const left = pairing ? Math.max(0, Math.round((new Date(pairing.expires_at).getTime() - now) / 1000)) : 0;
  const paired = state.data?.device;
  const expired = !paired && pairing !== null && (left === 0 || state.data?.expired);

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Pair a phone</DialogTitle>
          <DialogDescription>
            In the DocNest app, tap <strong>Scan QR code</strong> and point the camera here, or type the code.
          </DialogDescription>
        </DialogHeader>
        <ErrorNote error={error} />
        {paired ? (
          <div className="flex flex-col items-center gap-2 py-6 text-center">
            <CheckCircle2 className="size-10 text-emerald-600" />
            <div className="font-medium">{paired.name} is paired</div>
            <div className="text-sm text-muted-foreground">You can close this window.</div>
          </div>
        ) : pairing && !expired ? (
          <div className="flex flex-col items-center gap-3 py-2">
            {qr && <img src={qr} alt="Pairing QR code" className="size-60 rounded-md border bg-white p-2" />}
            <code className="rounded-md bg-muted px-3 py-1.5 text-lg tracking-widest">{pairing.code}</code>
            <div className="text-xs text-muted-foreground">
              Valid for {left} s · works once · waiting for your phone…
            </div>
          </div>
        ) : expired ? (
          <div className="flex flex-col items-center gap-3 py-6 text-sm text-muted-foreground">
            The code has expired.
            <Button variant="outline" onClick={start}>
              New code
            </Button>
          </div>
        ) : (
          !error && <Spinner />
        )}
        <DialogFooter>
          <Button onClick={onClose}>{paired ? "Done" : "Cancel"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
