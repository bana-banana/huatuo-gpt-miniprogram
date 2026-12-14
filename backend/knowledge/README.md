# 深港就医公开资料

本页整理公开来源中与共创项目有关的预约入口和收费信息。链接和下文引用的规则于 2026-12-14 核对。预约资格、号源和收费以对应机构当日公布的信息为准。

## 预约规则和入口

| 地区 / 机构 | 公开资料 | 适用范围 |
| --- | --- | --- |
| 香港医院管理局 | [家庭医学门诊服务简介](https://www.ha.org.hk/visitor/ha_view_content.asp?Parent_ID=10042&Content_ID=10052&Dimension=100&Lang=CHIB5&Ver=HTML&Change_Page=1) | 偶发性疾病患者可通过电话系统或 HA Go 预约未来 24 小时的诊症时段。 |
| 香港大学深圳医院 | [全科门诊常见问题](https://www.hku-szh.org/xgdxszyy/jyzn/cjwt/content/post_765133.html) | 全科可提前一周预约，现场预约不保证当天就诊。 |
| 深圳市第二人民医院 | [预约挂号](https://www.szrch.com.cn/ylfw/yygh/content/post_1232848.html) | 医院官方入口。 |
| 深圳市人民医院 | [预约挂号](https://www.szhospital.com/rmoamhwz/index?fid=A00708&mnuid=10&type_code=A07B08) | 医院官方入口。 |
| 深圳市眼科医院 | [挂号服务](https://www.sz-eyes.com.cn/kfzx/kffw/content/mpost_1977563.html) | 医院官方入口。 |
| 深圳市康宁医院 | [就医指南](https://www.szknyy.com/jy/ylfw/jyzn/content/post_940483.html) | 医院官方入口。 |
| 深圳市妇幼保健院 | [挂号指引](https://www.szmch.net.cn/jyzn/ghzy/) | 医院官方入口。 |

前两条规则同时收录在 [`appointments/general_outpatient.json`](appointments/general_outpatient.json)，供网关查询，附有出处和适用范围。其中的 24 小时和一周是预约窗口，不是实际候诊时长、平均等候时间或号源承诺。

## 公开收费出处

[香港医院管理局：费用及收费](https://www.ha.org.hk/visitor/fees_and_charges.asp?lang=CHIB5)所列收费自 2026-01-01 生效。以下是家庭医学诊所（包括综合诊所）的收费摘要，币种为港币：

| 医管局资格 | 每次诊症 | 每种药物 |
| --- | ---: | ---: |
| 符合资格人士 | 150 | 5 |
| 非符合资格人士 | 500 | 40 |

药物收费的计费周期、资格定义及减免条件以官方原表脚注为准。[深圳市医疗保障局：医疗服务价格项目通知及附件](https://hsa.sz.gov.cn/zwgk/zcfgjzcjd/zcfg/jggl/content/post_13043091.html)提供深圳一般治疗等项目的政府指导价，具体收费还要按医疗机构的价格档次和适用条件核对。

网关的 `/api/fee-table` 和 `/api/visit-fee` 默认继续读取虚构示例，不会把本页的公示价当成患者费用估算。仓库未收录院方原始收费表、药品目录原表及患者记录。
