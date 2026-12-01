# 工作台离线字体来源

取得日期：2026-11-18。字体二进制未修改、未做格式转换；直接作为静态文件分发，不增加构建依赖，不运行时请求外部字体服务。

| 本地文件 | 字体与字重 | 取得来源 | 字节数 | SHA-256 |
| --- | --- | --- | ---: | --- |
| `NotoSansSC-VF.ttf` | Noto Sans SC，可变字重 | 本机 `C:/Windows/Fonts/NotoSansSC-VF.ttf` 的逐字节副本 | 17773244 | `763146584cf0710223441356b4395e279021b0806c196614377a7a0174ae074a` |
| `IBMPlexSans-Regular.ttf` | IBM Plex Sans Regular，400 | [IBM 官方 Plex 仓库](https://raw.githubusercontent.com/IBM/plex/master/packages/plex-sans/fonts/complete/ttf/IBMPlexSans-Regular.ttf) | 207768 | `b47ebd72b5ce53b60f909033ff84d6fc12358cc147e2981f8c321ad3f36246b6` |
| `IBMPlexSans-Medium.ttf` | IBM Plex Sans Medium，500 | [IBM 官方 Plex 仓库](https://raw.githubusercontent.com/IBM/plex/master/packages/plex-sans/fonts/complete/ttf/IBMPlexSans-Medium.ttf) | 209592 | `a494d5a69fa094f7071a9ffbc98e86c85337d1a29f3fc1ff7c2e1c46161ddf27` |

两组字体均采用 SIL Open Font License 1.1，许可全文随字体保留：

- Noto Sans SC：[OFL-NotoSansSC.txt](OFL-NotoSansSC.txt)，来自 [Google Fonts 官方字体分发许可](https://raw.githubusercontent.com/google/fonts/main/ofl/notosanssc/OFL.txt)。本机文件的字体元数据保留原作者与许可；没有修改 Reserved Font Name。
- IBM Plex Sans：[OFL-IBMPlexSans.txt](OFL-IBMPlexSans.txt)，来自 [IBM 官方 Plex 许可](https://raw.githubusercontent.com/IBM/plex/master/LICENSE.txt)。保留 IBM 版权所有声明和 Reserved Font Name "Plex"。

前端引用 `/workbench-assets/fonts/NotoSansSC-VF.ttf`、`/workbench-assets/fonts/IBMPlexSans-Regular.ttf` 与 `/workbench-assets/fonts/IBMPlexSans-Medium.ttf`。Medium 是实际 500 字重，需要更粗字重时应使用相应字重的字体文件。
