# 摆补 · 小剧团当场戏服替换同尺兼容

松台小剧团有四名服装和舞台人员。开场前碰到原服破扣，备服只靠衣架尺码选，换色容易破坏同阵营色标，试穿后也可能被另一角色领走。摆补把演员、场次造型、备服实物、原衣留置和上场交接放在同组记录里。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18660/health
```

网关 18660、API 19660、数据库 18160。参数见 `GET /openapi.json`，以 `POST /auth/login` 登录后用 Bearer token。主管 `admin/admin-wangxu-demo` 登演出、角色和备服，签上场单。值班 `operator/operator-wangxu-demo` 报损、派匹配、封原衣和见证试穿。阅读 `viewer/viewer-wangxu-demo` 查演员穿用状态及交接。

1. 16:15 在 `CALL-MAT` 核对 `ROLE-SAGE` 的演员 `ACTOR-S6`，墨蓝长衣。原服 `COAT-OLD` 扣件损坏。
2. 录原服事故。原责物必须属于当天角色，不能拿另一演员的衣物报损。
3. worker 用 22 条试穿样本学习 Gower 距离下的五近邻加权表决。墨蓝 `COAT-GOOD` 最相似。红衣尺寸相当但不能作为同阵营替换。
4. 当场由该演员验证活动和快换，记录 `FIT-A`。原衣贴 `BAG-A` 临时保留在返修架。两件物资各留自己的编号。
5. 主管查试穿与留置后签演员交接。两角色都曾提同一件合用替换，先签的角色锁定实物，另一条留在待补。
6. 晚场另建一次通知并领可用蓝衣。返修袋中的原衣不能挪给另一场演员。

对胸围差、身高差、弹性按历史跨度缩放；阵营色、造型及快换用类别差，算 Gower 距离再找五个有结果的历史试穿。硬条件始终核对同色、轮廓、对象和物品独占。所有示例均为原创演出业务数据。

五服务为 Python 3.11/FastAPI、PostgreSQL、Redis、worker、Nginx。代码在 `backend/domain`、业务约束在 `backend/migrations`、种子在 `backend/scripts/seed_demo.py`。权限与状态见 `001_core.sql`、`020_damage_and_rank.sql`、`incident_book.py`。本地安装 `backend/requirements.txt`，配置数据库、Redis、JWT 后在 `backend` 运行 `uvicorn main:app` 及 `python -m core.queue_worker`。许可证见 [LICENSE](LICENSE)。
