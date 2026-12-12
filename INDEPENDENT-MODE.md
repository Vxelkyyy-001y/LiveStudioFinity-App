# Independent Mode — scope and safeguards

## Keputusan arsitektur

```text
HP A                                      HP B
VoxelLive A                               VoxelLive B
  HTTP 127.0.0.1:8766                       HTTP 127.0.0.1:8766
  MC WS 127.0.0.1:6464                      MC WS 127.0.0.1:6464
  TikTok session A                          TikTok session B
  local profile/data A                      local profile/data B
  Minecraft A                               Minecraft B
```

`127.0.0.1` pada HP A menunjuk ke HP A. `127.0.0.1` pada HP B menunjuk ke HP B. Port yang sama aman dipakai pada dua HP berbeda karena network stack keduanya terpisah.

## Yang tidak diubah

- Gift Rules dan Follow Mapping.
- Preset Manager, import/export/share preset.
- TikTok LIVE listener dan event feed.
- Login dan endpoint Cloud API yang sudah ada dalam payload referensi.
- Desain CSS dan interaksi JavaScript dashboard.
- Format commandRequest dan handler Minecraft yang tertanam dalam backend bytecode.

## Satu perubahan jaringan

- HTTP dashboard diikat ke `127.0.0.1`.
- Minecraft WebSocket diikat ke `127.0.0.1`.
- Alamat yang dikembalikan untuk dashboard juga dipaksa ke `127.0.0.1`.
- UI Minecraft Link menjelaskan penggunaan pada HP yang sama.

## Batas satu koneksi

Backend referensi sudah memuat logika: satu instalasi VoxelLive mengelola satu koneksi world Minecraft aktif pada satu waktu dan menolak koneksi Minecraft kedua. Perilaku ini dipertahankan; kita tidak membuat satu server berbagi koneksi antarpengguna.

## Penyimpanan

Arsip runtime yang diekstrak disimpan di direktori runtime internal terpisah. Data pengguna disimpan di `files/voxellive-data`. Saat payload runtime diperbarui, hanya direktori runtime/dependency yang diganti; direktori data pengguna tidak dihapus oleh installer payload.
