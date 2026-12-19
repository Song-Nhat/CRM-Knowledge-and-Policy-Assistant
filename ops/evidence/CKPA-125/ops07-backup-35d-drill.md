# OPS 07 DR Backup, Restore & Post-Restore Replay Report

- **Mode**: `drill-sqlite`
- **Executed At (VN)**: `2026-12-19T07:44:16.421503+07:00`
- **Ledger Captured At (VN)**: `2026-12-19T07:44:16.392815+07:00`
- **Ledger SHA-256**: `296a8ef7e4fb10d8a0418bb670840aee4a8aa380670b6925ebd7c0db084a7033`
- **RPO**: `1.00h` <= `24.00h` (met=`True`)
- **RTO**: `0.0274s` <= `14400s` (met=`True`)
- **Gate Passed**: `True`
- **Access Unlocked**: `True`

## Replay Counts

- Reapplied withdrawn policy versions: `1`
- Reapplied withdrawn document versions: `1`
- Reapplied passages (withdrawn/tombstoned): `2`
- Reapplied critical fields (withdrawn/tombstoned): `2`
- Reapplied revoked users: `1`
- Marked stale answer packages: `2`
- Retrieval cache epoch bumped: `False`

## Post-Replay Resurrection Verification (All Must Be 0)

- Resurrected withdrawn count: `0`
- Resurrected tombstone count: `0`
- Resurrected revoked users count: `0`
- Unmarked stale answers count: `0`
