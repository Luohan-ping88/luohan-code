# 分支梳理清单（只读，未删除任何分支）

- 基线：`1c8c6ab`（远端 main）；分支总数 140（本地 3 / 远端 137）
- 判定口径：`ahead = git rev-list --count main..branch`；`merged = git merge-base --is-ancestor branch main`。

## 分类汇总

| 建议 | 数量 |
|---|---|
| 无共同祖先（独立历史）→归档后弃用 | 64 |
| 已分叉→归档后弃用（需评审） | 62 |
| 已合并→可删除 | 11 |
| 研究分支→保留并评审 | 2 |
| 可分叉快进候选（需评审） | 1 |

## 有独立提交的分支（逐条）

| 分支 | 范围 | ahead | behind | 已合并 | merge-base | 改动顶层目录 | 建议 |
|---|---|---|---|---|---|---|---|
| `trae/solo-agent-dlu9BA` | remote | 27 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-qI2URG` | remote | 23 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-218c6626e72ba99f` | remote | 19 | 18 | 否 | 01dbf8cc | "deliverables/ .github/ config/ data/ deliverables/ docs/ models/ monitor/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-nwYgGl` | remote | 17 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-K4aH8A` | remote | 16 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-C3Aa4N` | remote | 14 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-BTM1vn` | remote | 13 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-PrY4zp` | remote | 13 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-nkANGN` | remote | 12 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-RX9Qgw` | remote | 11 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-e6fb2d6dddd35bc9` | remote | 11 | 18 | 否 | 01dbf8cc | "deliverables/ config/ data/ deliverables/ docs/ models/ monitor/ scripts/ | 已分叉→归档后弃用（需评审） |
| `trae/solo-agent-e1xPcz` | remote | 11 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-ZKaFmv` | remote | 10 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-C7wSGL` | remote | 9 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-JS6oaA` | remote | 9 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-STr6qt` | remote | 9 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-gzu7kv` | remote | 9 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-0IQEx7` | remote | 9 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-G4xs8B` | remote | 9 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-SEaC9o` | remote | 9 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-134333d70d8243f5` | remote | 8 | 22 | 否 | a1d610bf | "deliverables/ config/ knowledge_graph/ models/ monitor/ scripts/ src/ tests/ | 已分叉→归档后弃用（需评审） |
| `trae/solo-agent-4c0Sze` | remote | 8 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-DrKatm` | remote | 8 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-GZD6lW` | remote | 8 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-QkkAdO` | remote | 8 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-ifgssD` | remote | 8 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-wUvbuL` | remote | 8 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-n0gqia` | remote | 7 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-80Vu3C` | remote | 7 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-BeSz7V` | remote | 7 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-et6rGS` | remote | 7 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-j1sYs4` | remote | 7 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-lwe0ZW` | remote | 7 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-rn7NcB` | remote | 7 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-d664b8682d7666d0` | remote | 6 | 22 | 否 | a1d610bf | config/ data/ deliverables/ models/ monitor/ scripts/ src/ tests/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-xp699z` | remote | 6 | 258 | 否 | 9a34810b | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/solo-agent-1sGIfU` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-4FB9nf` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-AotiRK` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-H1wodL` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-T2m0wk` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-VSDPZ6` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-WK7OIl` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-Y7iOit` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-e3pYE0` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-lUil1i` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-vIr2gh` | remote | 6 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-66da7399f20c3926` | remote | 5 | 18 | 否 | 01dbf8cc | "deliverables/ config/ data/ docs/ models/ monitor/ scripts/ src/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-6mHEsY` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-A4ZM9y` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-RZtQAB` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-ZV8lni` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-a3cce51bca4a812f` | remote | 5 | 22 | 否 | a1d610bf | data/ docs/ models/ monitor/ scripts/ src/ tests/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-k0vOXl` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-yt6eQw` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-4uDEV3` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-CpLHef` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-GqwXqS` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-I4V6a0` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-J0A2Zd` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-JT2Odq` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-Jwej7q` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-MS5xq2` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-MpeSei` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-QYhwUP` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-aylFo9` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-ebgQvR` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-lUkumH` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-mXXpig` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-xM7J5r` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/solo-agent-xqrkEc` | remote | 5 | 321 | 否 | none | - | 无共同祖先（独立历史）→归档后弃用 |
| `trae/agent-22b0df88e745c2d1` | remote | 4 | 19 | 否 | 6ff5ef23 | data/ docs/ models/ monitor/ scripts/ src/ tests/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-b7819f03f9105012` | remote | 4 | 10 | 否 | babe859c | "deliverables/ .github/ deliverables/ monitor/ scripts/ src/ tests/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-eb813269b5406a4f` | remote | 4 | 22 | 否 | a1d610bf | data/ docs/ models/ monitor/ scripts/ src/ tests/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-25Fq3U` | remote | 3 | 149 | 否 | e79b39e4 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-3reW8v` | remote | 3 | 272 | 否 | d673075a | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-MgAwH0` | remote | 3 | 319 | 否 | a68f33ae | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-dvZZMd` | remote | 3 | 192 | 否 | e8b690b8 | .trae-html-share-packages/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-f2K69U` | remote | 3 | 301 | 否 | 65562d4d | PL5/ | 已分叉→归档后弃用（需评审） |
| `closeout/2026-12-26` | local | 2 | 0 | 否 | 1c8c6ab3 | "deliverables/ config/ deliverables/ models/ scripts/ src/ tests/ | 可分叉快进候选（需评审） |
| `research/pl5-radical-20261225` | remote | 2 | 4 | 否 | 7a78f725 | deliverables/ | 研究分支→保留并评审 |
| `trae/agent-4NT4q0` | remote | 2 | 162 | 否 | a986debe | .trae-html-share-packages/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-4a823b9ceb0ba1c8` | remote | 2 | 23 | 否 | d989bedd | config/ docs/ scripts/ src/ tests/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-ZJmLg0` | remote | 2 | 312 | 否 | 38012d59 | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-a9692942aa9515d7` | remote | 2 | 17 | 否 | a99ac478 | "pl5-round-2026-12-24/ pl5-round-2026-12-24/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-aEqXN1` | remote | 2 | 154 | 否 | d74b3352 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-btUmGZ` | remote | 2 | 152 | 否 | 148ffcf8 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-poHvYw` | remote | 2 | 170 | 否 | 1ac4ea90 | .trae-html-share-packages/ | 已分叉→归档后弃用（需评审） |
| `research/innovation-2026-12-17` | remote | 1 | 22 | 否 | a1d610bf | "research/ research/ | 研究分支→保留并评审 |
| `trae/agent-1zS0vj` | remote | 1 | 242 | 否 | fe756daa | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-2xT0kX` | remote | 1 | 314 | 否 | d3f25723 | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-3c911d1bbead1d8f` | remote | 1 | 4 | 否 | 7a78f725 | "deliverables/ data/ deliverables/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-48de64314649ac36` | remote | 1 | 4 | 否 | 7a78f725 | "pl5-archive/ pl5-archive/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-5YV8sE` | remote | 1 | 189 | 否 | f800cb24 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-7KJ7IC` | remote | 1 | 141 | 否 | 2c7b5762 | .screenshots/ .trae-html-share-packages/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-8A3bZw` | remote | 1 | 139 | 否 | e7fb08ea | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-8U3rxl` | remote | 1 | 228 | 否 | c64dc57d | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-8erzsz` | remote | 1 | 148 | 否 | 017cde75 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-9ed15a480f8c2b16` | remote | 1 | 4 | 否 | 7a78f725 | - | 已分叉→归档后弃用（需评审） |
| `trae/agent-CZDvMr` | remote | 1 | 177 | 否 | 49ecf9b8 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-FWi4Qk` | remote | 1 | 250 | 否 | e6ee73a6 | PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-ISaTED` | remote | 1 | 148 | 否 | 017cde75 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-ImsUCn` | remote | 1 | 164 | 否 | 85e134dd | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-NMrdYw` | remote | 1 | 244 | 否 | eaed2220 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-NuIpMm` | remote | 1 | 222 | 否 | 8cc2fef2 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-Om3kqN` | remote | 1 | 314 | 否 | d3f25723 | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-QKQbho` | remote | 1 | 232 | 否 | 95e810f3 | .trae-html-share-packages/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-RvCxPP` | remote | 1 | 131 | 否 | b331c476 | .screenshots/ .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-Sg4zX5` | remote | 1 | 131 | 否 | b331c476 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-SvPen7` | remote | 1 | 314 | 否 | d3f25723 | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-VHpwgB` | remote | 1 | 182 | 否 | 702b5b65 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-a591989192ae7118` | remote | 1 | 4 | 否 | 7a78f725 | "deliverables/ deliverables/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-aW7XHg` | remote | 1 | 294 | 否 | 898b8d73 | models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-bplfae` | remote | 1 | 309 | 否 | 25b0b411 | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-d1LJ81` | remote | 1 | 144 | 否 | 37d7ec38 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-d9Au6V` | remote | 1 | 161 | 否 | 80678ec7 | .trae-html-share-packages/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-dbI2Uq` | remote | 1 | 139 | 否 | e7fb08ea | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-dc9eecb0f1b6b6a9` | remote | 1 | 17 | 否 | a99ac478 | - | 已分叉→归档后弃用（需评审） |
| `trae/agent-eulwXE` | remote | 1 | 165 | 否 | 226779bb | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-f3gXmJ` | remote | 1 | 238 | 否 | 4f1d7772 | .trae-html-share-packages/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-jPjmg3` | remote | 1 | 309 | 否 | 25b0b411 | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-mmpitc` | remote | 1 | 173 | 否 | 7e62f724 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-nAMe0S` | remote | 1 | 262 | 否 | 6c7c48f0 | PL5/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-qNhRWM` | remote | 1 | 126 | 否 | 1b0e4db9 | .screenshots/ .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-sUKiKc` | remote | 1 | 157 | 否 | db715a9d | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-vW2YN0` | remote | 1 | 159 | 否 | 670a57c7 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-wxN39a` | remote | 1 | 141 | 否 | 2c7b5762 | .trae-html-share-packages/ PL5/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-xKj92Z` | remote | 1 | 186 | 否 | d5c12e6f | .trae-html-share-packages/ models/ | 已分叉→归档后弃用（需评审） |
| `trae/agent-zqnAYy` | remote | 1 | 192 | 否 | e8b690b8 | .trae-html-share-packages/ | 已分叉→归档后弃用（需评审） |
| `main` | local | 0 | 0 | 是 | 1c8c6ab3 | - | 已合并→可删除 |
| `main` | remote | 0 | 0 | 是 | 1c8c6ab3 | - | 已合并→可删除 |
| `trae/agent-16582342a7e4e6dd` | local | 0 | 0 | 是 | 1c8c6ab3 | - | 已合并→可删除 |
| `trae/agent-2qGzCY` | remote | 0 | 305 | 是 | f1f77bdb | - | 已合并→可删除 |
| `trae/agent-5ace5138827a0dda` | remote | 0 | 24 | 是 | 2b2d461a | - | 已合并→可删除 |
| `trae/agent-6NTI6P` | remote | 0 | 255 | 是 | 5a55918a | - | 已合并→可删除 |
| `trae/agent-7710d0cf3861a86e` | remote | 0 | 23 | 是 | d989bedd | - | 已合并→可删除 |
| `trae/agent-aECtG8` | remote | 0 | 268 | 是 | 5d79dea1 | - | 已合并→可删除 |
| `trae/agent-dn2Y4z` | remote | 0 | 282 | 是 | efc4b056 | - | 已合并→可删除 |
| `trae/agent-h7JiNx` | remote | 0 | 203 | 是 | 0fa81612 | - | 已合并→可删除 |
| `trae/agent-oety8b` | remote | 0 | 277 | 是 | 58fef036 | - | 已合并→可删除 |

## 建议口径

- **已合并→可删除**：tip 已是 main 祖先，删除不丢任何提交；
- **无独立提交→可删除**：与 main 同点或仅落后；
- **仅报告/产物提交→归档后可弃用**：分叉只改 `deliverables/`、`results/`、`docs/` 等，内容已在本轮报告中引用；
- **研究分支→保留并评审**：`research/*` 含未合并的方法论/实验提交，不按快照处理；
- **可分叉快进候选/已分叉→归档后弃用**：含生产代码改动但未合并，需人工评审后 cherry-pick 或整体归档（本轮未删、未改写历史）。
