# shop-django

_Built with AI assistance._

The back end of a small shop: a catalogue, a cart, and a checkout that takes
stock off the shelf for fifteen minutes while the customer pays. If they do not
pay, a Celery task puts the stock back. If they do, a second task sends one
confirmation email, however many times the message is delivered.

Django 5.2, Django REST Framework, MySQL 8.4, Celery on Redis. The tests use a
real MySQL, a real Redis and a real Celery worker.

```
catalog/models.py       categories and products (stock is an UNSIGNED column)
catalog/admin.py        stock level filter, hide, show and restock actions
catalog/views.py        public catalogue, staff-only writes, filters, search, paging
orders/models.py        cart, order, order lines (price frozen at checkout)
orders/services.py      checkout, pay, release, the expiry sweep
orders/tasks.py         expire_reservations, send_order_confirmation, requeue_confirmations
orders/admin.py         order filters, cancel and resend actions
shop/settings.py        env driven; the beat schedule lives here
tests/                  61 tests
```

## What happens at checkout

`checkout(user)` runs in one transaction:

1. Lock the cart row, so the same user pressing the button six times makes one
   order and five `EmptyCart` errors.
2. Read the products in the cart with `SELECT ... FOR UPDATE`, ordered by id.
3. If any line wants more than is left, raise `InsufficientStock` and change
   nothing. The API answers 409 with the SKU and the number left.
4. Create the order with `expires_at = now + 15 min`, move the units out of
   `Product.stock`, write the lines at today's price, empty the cart.

Stock is the shelf count that nobody has reserved. A pending order owns its
units until it is paid, cancelled or expired.

## The tasks

| Task | Schedule | Why it is safe to run twice |
|---|---|---|
| `orders.expire_reservations` | every 60 s (beat) | Takes the order's row lock and returns stock only if the order is still `pending` |
| `orders.send_order_confirmation` | queued after payment commits | Takes the row lock, returns `already-sent` if `confirmation_sent_at` is set |
| `orders.requeue_confirmations` | every 300 s (beat) | Only queues the task above, which is idempotent |

Workers use `acks_late`, so a worker killed mid task has its message delivered
again. That is the case the idempotency exists for.

## What actually ran

Python 3.12, Django 5.2.19, MySQL 8.4 and Redis 7.4 in Docker on a laptop.

- `pytest`: 61 tests pass (M), about 29 s for the lot (M).
- Parallel checkout: 16 threads, 16 separate users, 5 units. Exactly 5 orders
  and 11 `InsufficientStock`, stock ends at 0 (M). A second test mixes
  quantities of 1 to 3 against 10 units and checks sold plus left equals 10.
- 6 simultaneous checkouts by one user make 1 order (M).
- 10 payments and the reaper at once, with half the holds already expired: each
  order ends confirmed or expired, and the shelf count equals the expired ones (M).
- 8 workers calling the confirmation task on one order send 1 email (M).
- A real Celery worker on a real Redis queue: paying an order emails the
  customer, the same message queued 5 times sends 1 email, and the reaper runs
  on the worker (M).

Three of the guards were removed by hand to see if the suite noticed:

| Deliberate break | Result |
|---|---|
| Product rows read without `FOR UPDATE` | the parallel checkout test fails |
| Cart row read without `FOR UPDATE` | the double-click test fails |
| `robust=True` removed from the commit hook | the broker outage test fails |

## What broke while building

**A broker outage turned a paid order into an error.** `pay_order` queued the
confirmation from `transaction.on_commit`. With Redis down, the callback raised
after the commit, so the API answered 500 for an order that was already
confirmed, and the customer would press pay again. The hook is now
`robust=True`, which logs and carries on, and `requeue_confirmations` picks up
any confirmed order with no email after five minutes.

**A deadlock that did not happen.** The first suspicion was that two releases
touching the same two products in opposite order would deadlock. 24 threads did
not produce one, most likely because the unique index on cart lines hands the lines back in
product id order (not checked). The release still locks products in id order explicitly, and
the test stays as a guard, since the reason it passes is an index detail.

## What the suite cannot see

- **Payment is a button.** `POST /api/orders/<id>/pay/` confirms the order. There
  is no payment provider, so there are no webhooks, refunds or partial payments.
- **The email can go out twice in one case.** The email is sent inside the
  transaction that stamps `confirmation_sent_at`. If the process dies after the
  mail server accepted it and before the commit, the retry sends a second one.
  A transactional mail provider with its own idempotency key would close that.
- **Reservation time is the database clock against the app clock.** `expires_at`
  is written by the app and compared by the reaper in the app. Two hosts with
  skewed clocks would shift expiry by the skew.
- **Hot rows.** Every checkout for one product queues on that product's row lock.
  Fine for a shop, and it would be the first thing to measure for a flash sale.
- **PyMySQL, not mysqlclient.** Django 5.2 asks for mysqlclient. `shop/__init__.py`
  installs PyMySQL in its place so there is nothing to compile. That is a
  supported trick, not an official driver, and the suite has only run on it.
- **No GitHub run yet.** `.github/workflows/ci.yml` is written for MySQL 8.4 and
  Redis service containers but has not run on GitHub.
- The beat schedule is tested as names that exist, and the tasks are tested by
  calling them or through a worker. `celery beat` itself was not run as a process.

## API

| | |
|---|---|
| `POST /api/token/` | token login |
| `GET /api/products/` | public. `?category=`, `?min_price=`, `?max_price=`, `?in_stock=`, `?search=`, `?ordering=` |
| `POST /api/products/` | staff only, as are PUT, PATCH and DELETE |
| `GET /api/cart/`, `PUT /api/cart/` | `{"product": 3, "quantity": 2}`, quantity 0 removes the line |
| `POST /api/checkout/` | 201 with the order, 409 if stock is short, 400 for an empty cart |
| `GET /api/orders/` | own orders, staff see all. `?status=` |
| `POST /api/orders/<id>/pay/` | 409 once cancelled or expired |
| `POST /api/orders/<id>/cancel/` | returns the stock, 409 if not pending |

Hidden products are invisible to shoppers and counted for staff. Prices are
integer cents.

## Local setup

Needs Docker and Python 3.12.

    python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
    make up                      # MySQL 8.4 on 3306, Redis 7.4 on 6379
    .venv/bin/python manage.py migrate
    .venv/bin/pytest

Settings come from `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`
and `REDIS_URL`. The real worker tests purge the queue on that Redis database,
so point `REDIS_URL` at a spare one. For a live system run `make worker` and
`make beat` beside the web process.
