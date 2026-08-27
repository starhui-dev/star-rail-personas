# 崩坏：星穹铁道 BWiki 知识库

本目录保存角色主词条与角色语音页面的来源快照。它是资料检索层，不替代 `personas/` 和 `world/` 中的提示词整理。

## 目录结构

- `raw/`：指定页面当前修订的原始 Wikitext。
- `pages/`：同一修订经 BWiki 服务端渲染后的默认检索正文。
- `DEFAULT_INDEX.md`：角色主词条、角色语音和当前默认检索页。
- `INDEX.md`：全量快照索引。
- `REDIRECTS.md`：重定向页记录。
- `manifest.json`：页面、修订、分层与校验和。
- `siteinfo.json`：同步时的站点信息。

## 同步

完整角色快照使用标题清单，并可通过 SSH 中转 BWiki 请求：

```bash
python3 scripts/sync_bwiki.py --ssh-host aliyun-shanghai --titles-file sources/角色页面.txt --delay 0
```

星穹铁道仓库把 `aliyun-shanghai` 替换为可用的 SSH 主机，例如 `tencent-shanghai`。

本地网络可以直连时可省略 `--ssh-host`。不要用 `--max-pages` 覆盖默认知识库。

## 校验

```bash
python3 -m unittest discover -s tests -v
python3 scripts/sync_bwiki.py --check
```

BWiki 页面可能包含社区整理、历史活动和玩家内容。引用事实时仍按角色主词条和语音优先的规则复核。

来源入口：`https://wiki.biligame.com/sr/`
