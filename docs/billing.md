# 深港医助 · 两项门诊政策试算

2026-12-27 课堂版。启动时选 **0** → 体验虚构病例 → 费用预估 → 优惠政策。页面上方是原有的深圳全额预算；下方按另填的虚构账单试算。资格、项目和余额均由试用者模拟填写，不能代替官方核实。选择“恢复自费”、更换政策或就诊类型会清除本次试算。

### 长者医疗券

从年满 65 岁当年的 1 月 1 日起，合资格长者可使用账户现有券额。只填写虚构的出生年份，确认有效香港身份证或豁免登记证明书及服务资格。基础券每年发放 HK$2,000，累计上限 HK$8,000，两者都不是账户余额。住院、日间手术、预缴、单独购买药品或器材等另计。

- 深圳指定门诊：填就诊月份官方医疗券换算率（¥1 对应多少港元），不沿用上方预算的展示汇率。用券金额取合规费用、自选金额和可用券额折算为人民币后向下取分三者的最小值。扣券四舍五入至整港元。香港登记服务按港币原币计算。
- 例如合规费用 ¥300、换算率 1.255，选择尽量用券。余额 HK$200 可支付 ¥159.36，自付 ¥140.64；余额 HK$377 时扣 HK$377，自付 ¥0。1.255 仅用于举例。
- 指定基层服务先用未过期奖赏，再用基础券。同年合规基础券支出首次达到 HK$1,000，尚未领取时提示预计获 HK$500；每年最多一次，有效至次年年底。本次新奖赏不能抵本次费用。

### 医管局病人先导计划

2026-04-01 至 2027-03-31，限获批且已有医管局指定覆诊预约的合资格病人，在香港大学深圳医院对应门诊接受指定服务。偶发新病、住院、日间住院、急症、内窥镜、活检、PET 等不计入合规费用。普通合资格病人每次先付最多 ¥100，差额的资助以本期剩余额度为限，年度上限 ¥2,000。疑似豁免须医管局核实；同次就诊不得再用医疗券。

向本机同源 `POST /api/billing/estimate` 提交 JSON，示例为合规 ¥600、另付 ¥150：

```json
{"policy_choice":"ha_pilot","visit_date":"2026-12-27","hospital_id":"hku-szh","department_id":"内科","visit_type":"specialist","service_confirmed":true,"ha_followup_eligible":true,"ha_pilot_approved":true,"eligible_fee_rmb":600,"ineligible_fee_rmb":150,"ha_subsidy_remaining_rmb":2000}
```

返回节选：

```json
{"ok":true,"data":{"status":"estimated","currency":"CNY","original":750,"subsidy_rmb":500,"cash":250,"label":"按自报资料估算"}}
```

`policy_choice` 只能是 `none`、`hcv`、`ha_pilot` 之一。缺少计算依据时返回 `pending` 和 `cash: null`，叠加政策或多传字段返回 422。试算不调用模型，不连接医疗账户，不写入问诊上下文。

### 资料和更新

机构、科室、适用日期及金额见[政策配置](../backend/knowledge/payment_policies.json)。清单仅用于指定服务试算，实际适用性以院方为准。更新配置后重启本机网关。

- 香港卫生署：[资格和金额](https://www.hcv.gov.hk/sc/hcvs/service_area.html)、[使用限制](https://www.hcv.gov.hk/sc/hcvs/about_restrictions.html)、[奖赏及期限](https://www.hcv.gov.hk/sc/use_of_vouchers/pilot_reward_scheme.html)。
- 深圳适用服务：[港大深圳医院及社区中心](https://www.hcv.gov.hk/sc/shenzhen/background.html)、[大湾区试点及开展日期](https://www.hcv.gov.hk/sc/hcv_gba_pilot_scheme/background.html)、[医疗券换算](https://www.hcv.gov.hk/sc/hcv_gba_pilot_scheme/highlights.html)。
- 香港医院管理局：[先导计划常见问题（第 1–10 题）](https://www.ha.org.hk/haho/ho/cc/FAQs_Pilot_SchemeTC.pdf)。
