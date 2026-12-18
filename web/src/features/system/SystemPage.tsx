import { cn } from "cn";
import { Monitor, Wifi, Zap } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { failureText } from "@/features/recording/errors";
import { TONES } from "@/features/status/tones";
import {
  type SystemInfo,
  useGetPlayerQuery,
  useGetSystemQuery,
  useRebootMutation,
  useShutdownMutation,
} from "@/shared/api/generated";
import { Appear } from "@/shared/motion/Appear";
import { PageRow, RowNotice } from "@/shared/PageRow";
import { addressUrl } from "./address";
import { joinNotice } from "./join";
import { powerWarning } from "./power";
import { wlanMode } from "./wlan";

// So „jetzt“ in the power warning follows the Pi.
export const SYSTEM_POLL_MS = 10_000;

export function SystemPage() {
  const { data, isError } = useGetSystemQuery(undefined, {
    pollingInterval: SYSTEM_POLL_MS,
  });
  return (
    <div className="space-y-4">
      <Appear index={0}>
        {data ? (
          <SystemCard info={data} />
        ) : (
          <p className="py-4 text-muted-foreground">
            {isError ? "System nicht erreichbar." : "Lade System …"}
          </p>
        )}
      </Appear>
      <Appear index={1}>
        <WlanRow info={data} />
      </Appear>
      <Appear index={2}>
        <PlayerRow />
      </Appear>
      <Appear index={3}>
        <PowerCard />
      </Appear>
    </div>
  );
}

/** Joining another WLAN; the news of the last switch, as its page has it. */
function WlanRow({ info }: { info: SystemInfo | undefined }) {
  const notice = info?.wlan.join ? joinNotice(info.wlan.join) : null;
  return (
    <PageRow
      to="/system/wlan"
      icon={Wifi}
      title="WLAN wechseln"
      description="Die Zeitmaschine mit einem anderen WLAN verbinden."
      notice={notice && <RowNotice tone={notice.tone} text={notice.text} />}
    />
  );
}

/**
 * What the player shows. While the ring of the service mode is on, the
 * row says so in amber: at a festival it goes off, and should not be
 * forgotten (E6).
 */
function PlayerRow() {
  const { data } = useGetPlayerQuery();
  return (
    <PageRow
      to="/system/player"
      icon={Monitor}
      title="Player"
      description="Wie das Bild steht, was der Player zeigt und wie er Szenen startet."
      notice={
        data?.service_ring && (
          <RowNotice
            tone="warn"
            text="Servicemodus-Ring an: für den Festivalbetrieb ausschalten."
          />
        )
      }
    />
  );
}

function SystemCard({ info }: { info: SystemInfo }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Zeitmaschine</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <PowerAlert info={info} />
        <dl className="space-y-2">
          <div className="grid grid-cols-[8rem_1fr] gap-2">
            <dt className="text-muted-foreground">Version</dt>
            <dd className="min-w-0 font-mono wrap-anywhere">{info.version}</dd>
          </div>
          <div className="grid grid-cols-[8rem_1fr] gap-2">
            <dt className="text-muted-foreground">Rechnername</dt>
            <dd className="min-w-0 font-mono wrap-anywhere">
              {info.host_name}
            </dd>
          </div>
          <div className="grid grid-cols-[8rem_1fr] gap-2">
            <dt className="text-muted-foreground">WLAN</dt>
            <dd className="min-w-0">
              <Wlan info={info} />
            </dd>
          </div>
          <div className="grid grid-cols-[8rem_1fr] gap-2">
            <dt className="py-3 text-muted-foreground">Adressen</dt>
            <dd className="min-w-0">
              <Addresses info={info} />
            </dd>
          </div>
        </dl>
      </CardContent>
    </Card>
  );
}

/** Under-voltage now or since boot, and what to do about it. */
function PowerAlert({ info }: { info: SystemInfo }) {
  const warning = powerWarning(info.throttled);
  if (warning === null) return null;
  return (
    <div
      role={warning.role}
      className={cn("flex gap-2 rounded-md p-3", TONES[warning.tone])}
    >
      <Zap className="mt-0.5 size-5 shrink-0" aria-hidden />
      <div className="space-y-1">
        <p className="font-medium">{warning.title}</p>
        <p className="text-foreground">{warning.advice}</p>
      </div>
    </div>
  );
}

/**
 * Mode and network name; a hotspot that came up by itself at boot says
 * why, and that a reboot ends it.
 */
function Wlan({ info }: { info: SystemInfo }) {
  const { wlan } = info;
  return (
    <>
      <span className="block wrap-anywhere">
        {wlanMode(wlan)}
        {wlan.ssid && ` „${wlan.ssid}“`}
      </span>
      {wlan.automatic && (
        <span className="block text-sm text-muted-foreground">
          Nur bis zum nächsten Neustart, danach wieder Client.
        </span>
      )}
    </>
  );
}

/**
 * The .local name first: the same link in hotspot and client mode. The
 * IP addresses below it, smaller, for a phone that cannot resolve it.
 */
function Addresses({ info }: { info: SystemInfo }) {
  if (!info.local_name && info.addresses.length === 0) {
    return <span className="block py-3">keine gefunden</span>;
  }
  return (
    <>
      {info.local_name && (
        <a
          href={addressUrl(info.local_name, location.port)}
          className="flex min-h-11 items-center font-mono wrap-anywhere text-primary underline-offset-4 hover:underline"
        >
          {addressUrl(info.local_name, location.port)}
        </a>
      )}
      {info.addresses.map((address) => {
        const url = addressUrl(address, location.port);
        return (
          <a
            key={address}
            href={url}
            className="flex min-h-11 items-center font-mono text-sm wrap-anywhere text-muted-foreground underline-offset-4 hover:underline"
          >
            {url}
          </a>
        );
      })}
    </>
  );
}

/** Shutting down cannot be undone from the phone, so both ask first. */
function PowerCard() {
  const [shutdown] = useShutdownMutation();
  const [reboot] = useRebootMutation();
  const [sent, setSent] = useState<string | null>(null);
  // Set on the tap, not on the answer: a second tap while the dialog
  // closes must not send a second request. Stays set once sent.
  const [pending, setPending] = useState(false);

  async function run(
    action: () => { unwrap(): Promise<unknown> },
    message: string,
  ) {
    setPending(true);
    try {
      await action().unwrap();
      setSent(message);
    } catch (error) {
      setPending(false);
      toast.error(failureText(error));
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Gerät</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {sent !== null && (
          <p
            role="status"
            className="rounded-md bg-primary/15 p-2 text-primary"
          >
            {sent}
          </p>
        )}
        <div className="grid grid-cols-2 gap-2">
          <PowerDialog
            label="Neu starten"
            title="Pi neu starten?"
            text="Der Pi startet neu. Aufnahme und Anzeige stoppen kurz und laufen danach von selbst weiter."
            confirm="Jetzt neu starten"
            disabled={pending}
            onConfirm={() =>
              run(
                reboot,
                "Neustart gesendet. Die Seite verbindet sich danach von selbst wieder.",
              )
            }
          />
          <PowerDialog
            label="Herunterfahren"
            title="Pi herunterfahren?"
            text="Der Pi fährt herunter. Aufnahme und Anzeige stoppen. Zum Einschalten Strom kurz trennen."
            confirm="Jetzt herunterfahren"
            disabled={pending}
            onConfirm={() =>
              run(
                shutdown,
                "Herunterfahren gesendet. Die Verbindung bricht gleich ab.",
              )
            }
          />
        </div>
      </CardContent>
    </Card>
  );
}

function PowerDialog({
  label,
  title,
  text,
  confirm,
  disabled,
  onConfirm,
}: {
  label: string;
  title: string;
  text: string;
  confirm: string;
  disabled: boolean;
  onConfirm: () => void;
}) {
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button variant="destructive" disabled={disabled}>
          {label}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{text}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Abbrechen</AlertDialogCancel>
          <AlertDialogAction
            variant="destructive"
            disabled={disabled}
            onClick={onConfirm}
          >
            {confirm}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
