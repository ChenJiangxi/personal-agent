# 会员

## 免费和会员

| | 免费 | 会员 |
|---|---|---|
| 每天发消息 | 5 条（`FREE_DAILY_MESSAGES`） | 200 条（`MEMBER_DAILY_MESSAGES`） |
| 提醒、记账、清单、收藏、日记、身边的人、目标、文档、健康 | 能用 | 能用 |
| 早报、关注的话题 | — | 能用 |
| 自动化、盯网页、帮你盯着 | — | 能用 |
| 后台任务、邮箱、做图、录音纪要 | — | 能用 |
| 到点替你查好内容再发的提醒 | 只能设普通提醒 | 能用 |
| 约好的跟进 | 到点问一句固定的话 | 按上下文自然地问 |
| 晚间复盘来问 | — | 能用（日记页自己写不限） |
| 主动找你 | 只提生日纪念日 | 完整 |

- 条数按用户发的消息算，不按模型调用算（一条消息可能调好几次模型）。页面上点完成、改期、记一笔不算条数。
  模型出错没回成的那条退回；条数用完后发来的图片和文件不再识别。
- 另有每人每天模型调用上限 `USER_DAILY_LLM_CALLS`，只防失控，正常用不到。
- 只给会员的工具在 `services/membership.MEMBER_TOOLS`，后台作业在 `jobs.py` 里按 `membership.is_member` 跳过。
  会员到期后建好的自动化、盯着、话题都保留，只是不跑；续费后接着用。
- `MEMBERSHIP_ENABLED=false`（默认）时人人按会员算，条数只计不限。虚拟支付开通前先这样上线。
- 没配 `MP_PUSH_TOKEN` 时不开放购买，`/wechat/mp` 也拒收：Token 为空时签名谁都算得出来，会被伪造发货通知。

## 怎么收钱

微信规定会员属于虚拟商品，只能用**小程序虚拟支付**，不能用普通微信支付，也不能引导去 App、网页、公众号付款。

- 开通：已认证小程序，主体为企业、事业单位或个体工商户，营业执照；单独申请虚拟支付商户号，审核 1–7 个工作日。
- 苹果手机也能买（走苹果支付，没有沙箱，测试要真付钱）。手续费：安卓目前 1%（标准 10%），苹果目前 12%。
- 第一版卖**单次购买**的月卡、年卡。自动续费要上线满 90 天、企业主体、日活门槛、保证金，够条件后再申请；
  会员专属的长期订阅消息也只开给自动续费用户（且只有安卓）。

## 流程

1. 小程序点购买：先 `wx.login` 拿 code → `POST /api/member/orders`。
2. 服务端用 code 换 session_key，存一笔 `created` 订单，签好 `signData`：
   `paySig = hmac_sha256(AppKey, "requestVirtualPayment&" + signData)`，`signature = hmac_sha256(session_key, signData)`。
3. 小程序 `wx.requestVirtualPayment` 拉起付款。
4. 到账以微信的发货通知为准：`POST /wechat/mp` 收到 `xpay_goods_deliver_notify`，核对订单、用户、商品后加天数，回 `ErrCode=0`。
5. 通知可能丢：小程序付完调一次 `/check`；后台 `jobs.pay_checks` 对 2 天内没到账的单定时调 `/xpay/query_order`，
   查到已付款就加天数；如果是「已付款待发货」，再调 `/xpay/notify_provide_goods` 标成已发货。
6. 同一笔订单只加一次（`created/closed → paid` 用带条件的 UPDATE；超过 2 天本地关掉的单后来到账也照加）；
   改到期时间时按用户加锁并重新读库，两笔同时到账不会互相覆盖。退款通知 `xpay_refund_notify` 按退款金额占比扣回天数。
7. 续费时从原到期日往后加；账号合并时订单和剩下的会员时间一起转过去。

## 上线前要办的（只有主体能办）

1. 小程序认证；小程序和服务号绑同一个开放平台账号（账号合并靠 unionid）。
2. 申请虚拟支付；在「道具管理」建月卡、年卡两个道具，记下道具 ID 和价格。
3. 「虚拟支付 → 基本配置」拿 OfferID、现网 AppKey、沙箱 AppKey；配好小程序简称（苹果支付要用）。
4. 「开发管理 → 消息推送」：URL `https://域名/wechat/mp`，JSON，安全模式，Token 和 EncodingAESKey 自己生成。
5. 填 `.env`：`MEMBERSHIP_ENABLED=true`、`MEMBER_PRODUCTS`、`XPAY_OFFER_ID`、`XPAY_APP_KEY`、`XPAY_SANDBOX_APP_KEY`、
   `XPAY_ENV`、`MP_PUSH_TOKEN`、`MP_PUSH_AES_KEY`。先用 `XPAY_ENV=1` 在安卓上走沙箱，再切现网。

参考：developers.weixin.qq.com 的 virtual-payment.html、virtual-payment/devplan.html、vips.html、vip.html，
以及 server/API/VirtualPayment 下的 query_order、refund_order、notify_provide_goods。
