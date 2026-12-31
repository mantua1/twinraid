# TwinRaid neu installieren

Diese Anleitung führt eine **neue** Installation in einem Durchgang auf den Stand von Version 1.0. Wer schon eine ältere Version hat, folgt stattdessen dem Update-Abschnitt seiner Version in [EINRICHTUNG.md](EINRICHTUNG.md). Dort stehen auch Hintergründe, alle Tests und die Fehlerbilder (Abschnitt 23).

**Klein** ist der Server, der immer läuft, die Daten hält und TwinRaid ausführt. **Groß** ist der Server, der nur bei Bedarf läuft und die Spiegel bekommt.

> **Skripte nur aus dieser Anleitung nehmen.** Die Abschnitte 9, 12, 13 und 15 der EINRICHTUNG laden zu ihren Tests ältere Fassungen; TwinRaid 1.0 arbeitet nur mit `source-guard.sh` ab Version 5 und `guard.sh` ab Version 3.

## Voraussetzungen

- Beide Server mit Unraid 7.3 oder neuer, geprüft mit 7.4.1.
- **Klein:** ZFS-Pool `mainpool`. Jede Share, die gespiegelt werden soll, ist dort ein eigenes Dataset (`zfs list` zeigt `mainpool/<Share>`).
- **Groß:** ZFS-Pool `mainpool` nur für die Spiegel. VMs, `domains` und `system` liegen auf einem anderen Pool, der Docker-Dienst ist aus.
- Auf **beiden** Servern ist das Boot-Medium nicht freigegeben: **Main → Flash** → *SMB Security Settings* und *NFS Security Settings* → **Export** `No`. Dort liegen später SSH-Keys.
- Groß bekommt eine feste IP, TwinRaid eine freie feste IP und eine feste MAC (EINRICHTUNG, Abschnitt 1).

## Schritt 1: TwinRaid in der Simulation starten

EINRICHTUNG, **Abschnitte 1 bis 8**, der Reihe nach: Werte notieren, Ordner und `twinraid.yaml` anlegen, Container installieren, Passwort setzen, erste Anmeldung und CA-Zertifikat. Danach läuft TwinRaid mit simulierten Servern; an den echten ändert sich nichts.

In `twinraid.yaml` bleiben vorerst alle `actions` auf `false` und `sync.schedule.enabled` auf `false`.

## Schritt 2: Unraid Groß vorbereiten

1. **SSH einschalten:** *Settings → Management Access* → **Use SSH** `Yes`.
2. **`guard.sh` holen,** im Unraid-Terminal von **Groß**:

```bash
mkdir -p /boot/config/twinraid
wget -O /tmp/guard.sh \
  https://raw.githubusercontent.com/mantua1/twinraid/v1.0.0/host-scripts/guard.sh
echo "5f779c29e8f572ba34c5aeaa04bca5b21632c441fc05cc0afd2bc7f7da46e796  /tmp/guard.sh" | sha256sum -c
```

Erwartet als letzte Zeile `/tmp/guard.sh: OK`. Sonst hier abbrechen.

```bash
if echo "5f779c29e8f572ba34c5aeaa04bca5b21632c441fc05cc0afd2bc7f7da46e796  /tmp/guard.sh" | sha256sum -c --status; then
  cp /tmp/guard.sh /boot/config/twinraid/guard.sh.neu
  mv /boot/config/twinraid/guard.sh.neu /boot/config/twinraid/guard.sh
  head -2 /boot/config/twinraid/guard.sh
else
  echo "Nichts kopiert: Die SHA-256 von /tmp/guard.sh stimmt nicht."
fi
```

Die zweite Zeile nennt `Version 4`.

3. **Gaming-VM eintragen,** mit dem Namen genau wie im Reiter **VMs** (wer keine VM steuern will, lässt das aus):

```bash
uuid="$(virsh domuuid "Windows 11 Gaming")" && printf 'vm %s\n' "$uuid" > /boot/config/twinraid/power.conf
cat /boot/config/twinraid/power.conf
```

4. **Share für die Spiegel:** Reiter **Shares** → **Add Share** → Name `twinraid-mirror`, **Primary storage** `mainpool`, **Secondary storage** `None`, **Export** `No` (SMB und NFS).
5. **Namen freihalten:** Auf Groß darf es keine Share-Konfiguration mit dem Namen einer gespiegelten Share geben, und der VM-Manager darf nicht auf eine zeigen (häufig `isos`). Prüfen und beheben: EINRICHTUNG 13.2, Punkte 3 bis 5.
6. **Grenze für den ZFS-Cache:** *Settings → Disk Settings* → **Tunable (zfs_arc_max)** auf einen festen Wert (EINRICHTUNG 13.6).
7. **Wake-on-LAN, Auto-Start des Arrays und der Netzschalter der Windows-VM:** EINRICHTUNG 11.1. Danach einmal prüfen, dass Groß nach dem Herunterfahren **aus bleibt** und sich wecken lässt. Geht es von selbst wieder an, hilft EINRICHTUNG, Abschnitt 23.

## Schritt 3: Echtbetrieb und Aktionen

1. EINRICHTUNG, **Abschnitt 10**: Modus `real`, SSH-Keys „status“ und „power“, Hostkey bestätigen. `twinraid-admin trust-host-key target` meldet dabei `twinraid-guard 4 status ok`.
2. In `twinraid.yaml` unter `actions` freischalten, was TwinRaid darf (`wake`, `vm`, `shutdown`), Rechte prüfen (`chmod 644`), TwinRaid neu starten.
3. Jede Aktion einmal ausprobieren: Groß wecken, VM starten und herunterfahren, Groß herunterfahren. Ausführlich: EINRICHTUNG 11.6 bis 11.12.

## Schritt 4: Eigenes Dataset für TwinRaid

EINRICHTUNG, **Abschnitt 14**. Pflicht, bevor `appdata` gespiegelt wird: Sonst landeten die Secrets von TwinRaid auf Groß. Die Kontrolle mit `self_dataset` geht erst nach Schritt 5.

## Schritt 5: Wächter auf Unraid Klein

1. **Test-Share anlegen:** Reiter **Shares** → **Add Share** → Name `twinraidtest`, **Primary storage** `mainpool`, **Secondary storage** `None`, **Export** `No`.
2. **Wächter holen,** im Unraid-Terminal von **Klein**:

```bash
mkdir -p /boot/config/twinraid
wget -O /tmp/source-guard.sh \
  https://raw.githubusercontent.com/mantua1/twinraid/v1.0.0/host-scripts/source-guard.sh
echo "ad805b038254771cd3000264bbcda8d1d530ff1a8bb45021ea0c3c5d7d182902  /tmp/source-guard.sh" | sha256sum -c
```

Erwartet als letzte Zeile `/tmp/source-guard.sh: OK`. Sonst hier abbrechen.

```bash
if echo "ad805b038254771cd3000264bbcda8d1d530ff1a8bb45021ea0c3c5d7d182902  /tmp/source-guard.sh" | sha256sum -c --status; then
  cp /tmp/source-guard.sh /boot/config/twinraid/source-guard.sh.neu
  mv /boot/config/twinraid/source-guard.sh.neu /boot/config/twinraid/source-guard.sh
  head -2 /boot/config/twinraid/source-guard.sh
else
  echo "Nichts kopiert: Die SHA-256 von /tmp/source-guard.sh stimmt nicht."
fi
```

Die zweite Zeile nennt `Version 6`.

3. **Konfiguration anlegen.** Der Kasten legt die Datei nur an, wenn es sie noch nicht gibt. In der ersten Zeile die IP von Groß eintragen:

```bash
GROSS=192.0.2.11
F=/boot/config/twinraid/source-guard.conf
if [ -e "$F" ]; then
  echo "source-guard.conf gibt es schon, nichts geändert."
elif [ "$GROSS" = 192.0.2.11 ]; then
  echo "Nichts angelegt: In der ersten Zeile die IP von Groß eintragen."
else
  printf 'dataset twinraidtest\ntarget_host %s\nnotify on\n' "$GROSS" > "$F"
fi
cat "$F"
bash /boot/config/twinraid/source-guard.sh check-config
```

Erwartet: `Konfiguration in Ordnung: 0 Container freigegeben, 1 Datasets.` Alle weiteren Schlüssel haben Standardwerte (siehe `host-scripts/source-guard.conf.example`). `notify on` schaltet Benachrichtigungen über Unraid ein; wohin sie gehen, steht auf Klein unter *Settings → Notifications*.

4. **Start beim Hochfahren:** `nano /boot/config/go` und **vor** der Zeile mit `emhttp` einfügen:

```bash
/bin/bash /boot/config/twinraid/source-guard.sh start
```

5. **Jetzt starten:**

```bash
bash /boot/config/twinraid/source-guard.sh start
sleep 5
bash /boot/config/twinraid/source-guard.sh status
```

Erwartet: `Der Wächter läuft (PID …).`, `"protocol":5`, `"version":6`, `"error":null`.

6. **Erst jetzt die zwei Pfade in TwinRaid eintragen:** Reiter **Docker** → *TwinRaid* → **Edit**. **Wächter: Auftragsdatei** `/run/twinraid-source-guard/in/request` (`Read/Write`), **Wächter: Status** `/run/twinraid-source-guard/state` (`Read Only`) → **Apply**. Die Kachel **Unraid Klein** zeigt „Wächter: aktiv“.

> **Die Reihenfolge ist wichtig:** Startet TwinRaid mit den Pfaden, bevor der Wächter lief, legt Docker an der Stelle der Auftragsdatei ein Verzeichnis an. Abhilfe: EINRICHTUNG 12.9.

## Schritt 6: Klein und Groß verbinden

1. **Klein: Key anlegen.** Die Ausgabe ist eine Zeile, die mit `restrict,from=` beginnt:

```bash
bash /boot/config/twinraid/source-guard.sh init-key
```

2. **Groß: Zeile eintragen.** *Users → root → SSH authorized keys*, vollständig in eine neue Zeile. **Save**.
3. **Groß: Spiegel und Rechte.** UID und GID 64000 müssen frei sein; die beiden `awk` geben nichts aus:

```bash
[ -e /boot/config/twinraid/mirror.conf ] || printf 'mirror twinraidtest\n' > /boot/config/twinraid/mirror.conf
cat /boot/config/twinraid/mirror.conf
awk -F: '$3 == 64000 || $4 == 64000' /etc/passwd
awk -F: '$3 == 64000' /etc/group
```

Dann genau diese Rechte vergeben, nur hier und nur für UID 64000. Sie erlauben das Anhängen von Snapshots, aber kein Löschen und kein Zurücksetzen:

```bash
zfs allow -u 64000 acltype,atime,canmount,checksum,compression,copies,create,dedup,devices,exec,mount,mountpoint,primarycache,quota,readonly,receive:append,recordsize,refquota,refreservation,reservation,secondarycache,setuid,sharenfs,sharesmb,snapdir,sync,userprop,xattr mainpool/twinraid-mirror
zfs allow mainpool/twinraid-mirror
```

Erwartet: die Überschrift `Local+Descendent permissions:` und eine einzige Zeile `user (unknown: 64000) …` mit denselben 28 Rechten.

4. **Klein: Hostkey von Groß bestätigen.** Den Fingerabdruck mit der Ausgabe von `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` auf Groß vergleichen und nur bei Gleichheit `yes` eingeben:

```bash
bash /boot/config/twinraid/source-guard.sh trust-target
```

Erwartet: `OK: guard.sh antwortet (twinraid-guard 4 sync ok).`

5. **Groß: Kontrolle:**

```bash
SSH_ORIGINAL_COMMAND=check bash /boot/config/twinraid/guard.sh sync
```

Erwartet: `mirror twinraidtest state=absent …` und `summary root=ok conf=ok deleg=ok receive=idle clones=0 …`.

## Schritt 7: Erster Sync

1. In `twinraid.yaml` `sync.shares` auf `- twinraidtest` und `actions.sync_dry_run` und `actions.sync` auf `true` stellen, `chmod 644`, TwinRaid neu starten.
2. Eine kleine Datei in die Share `twinraidtest` legen.
3. **Nur Probelauf**: „Probelauf abgeschlossen; Senden wäre möglich.“
4. **Jetzt synchronisieren**: „erfolgreich“. **Einstellungen → Spiegel** zeigt `twinraidtest` auf allen drei Ebenen.

## Schritt 8: Echte Shares, eine nach der anderen

EINRICHTUNG, **Abschnitt 19**, zuerst eine kleine Share ohne Container, `appdata` zuletzt. Die fertigen Zeilen zeigt **Einstellungen → Neue Share einrichten**. Container, die in eine Share schreiben, gehören als `allow` in `source-guard.conf`, damit der Wächter sie für den Snapshot kurz anhält.

**Bevor du dich auf den Spiegel verlässt,** übst du einmal den Notbetrieb nach [WIEDERHERSTELLUNG.md](WIEDERHERSTELLUNG.md). Ein Spiegel ist außerdem kein vollständiges Backup: Beide Server stehen am selben Ort.

## Schritt 9: Zeitplan

Unter `sync.schedule` `days`, `time` und `timezone` einstellen, dann `enabled: true` und TwinRaid neu starten. Kachel **Sync** zeigt den nächsten Termin. Was `wake_target`, `shutdown_after` und `gaming_vm.shutdown_target_after` tun, steht in EINRICHTUNG, Abschnitt 21.

## Updates

EINRICHTUNG, **Abschnitt 24**. Der Abschnitt der jeweiligen Version sagt, ob sich ein Skript auf den Servern ändert. Immer zuerst TwinRaid, dann die Skripte.
