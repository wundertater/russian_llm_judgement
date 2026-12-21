"""Хранит двуязычные условия, реализации и контрольные примеры 48 задач на Python.

В русской и английской версиях задания код совпадает, меняется только текст условия.
Примеры проверяются при сборке данных и отдельно через examples/check_programming.py.
"""


from textwrap import dedent


def task(key, topic, en, ru, implementation, original, error, cases):
    """Создаёт две реализации задачи и связывает их с одним набором тестов.

    Аргументы original и error задают единственную замену в исходном коде.
    Если фрагмент отсутствует или встречается несколько раз, сборка останавливается.
    """
    correct = dedent(implementation).strip()
    if correct.count(original) != 1 or original == error:
        raise ValueError(f"Invalid change for {key}")
    return {
        "key": key,
        "topic": topic,
        "en": en,
        "ru": ru,
        "correct": correct,
        "incorrect": correct.replace(original, error, 1),
        "cases": cases,
    }


# В каждой задаче после кода указаны заменяемый фрагмент, его ошибочная версия
# и пары из аргументов функции и ожидаемого результата.
TASKS = [
    task("supplier_quote", "supplier_selection",
         "Each quote is (name, price, shipping). Return the name with the lowest total cost. On ties choose the lexicographically smallest name. Return None if there are no quotes.",
         "Каждое предложение задано тройкой (название, цена, доставка). Верните название поставщика с минимальной полной стоимостью. При равенстве выберите лексикографически наименьшее название. Для пустого списка верните None.",
         """
         def solution(quotes):
             if not quotes:
                 return None
             return min(quotes, key=lambda q: (q[1] + q[2], q[0]))[0]
         """, "q[1] + q[2]", "q[1]",
         [([[]], None), ([[('A', 8, 9), ('B', 10, 2)]], 'B'), ([[('B', 5, 5), ('A', 5, 5)]], 'A')]),
    task("reorder_amount", "inventory",
         "Return the number of units to order to reach target stock. Count both units on hand and units already in transit. If the total reaches or exceeds the target, return 0.",
         "Верните количество единиц, которое нужно заказать до целевого запаса. Учитывайте остаток на складе и товар в пути. Если их сумма достигает или превышает цель, верните 0.",
         """
         def solution(on_hand, in_transit, target):
             return max(0, target - on_hand - in_transit)
         """, " - on_hand - in_transit", " - on_hand",
         [([4, 3, 10], 3), ([4, 0, 10], 6), ([4, 8, 10], 0)]),
    task("budget_gap", "budgeting",
         "Given a list of expenses and a budget, return the amount by which total expenses exceed the budget, or 0 if expenses fit within the budget.",
         "По списку расходов и бюджету верните величину перерасхода. Если сумма расходов укладывается в бюджет, верните 0.",
         """
         def solution(expenses, budget):
             return max(0, sum(expenses) - budget)
         """, "sum(expenses) - budget", "budget - sum(expenses)",
         [([[4, 9], 10], 3), ([[4, 6], 10], 0), ([[], 10], 0)]),
    # Параллельные работы завершатся, когда закончится самое длинное направление.
    # Для длительностей 2 + 4 и 3 + 2 эталон вернёт 6, а вариант с min вернёт 5.
    task("critical_chain", "project_scheduling",
         "Given a nonempty list of parallel workstreams, each a list of durations of sequential tasks, return the time when every workstream will be complete.",
         "Дан непустой список параллельных направлений работ. Каждое направление задано списком длительностей последовательных задач. Верните время завершения всех направлений.",
         """
         def solution(workstreams):
             return max(sum(tasks) for tasks in workstreams)
         """, "max(sum", "min(sum",
         [([[[2, 4], [3, 2]]], 6), ([[[8, 1]]], 9), ([[[], [2]]], 2)]),
    task("required_staff", "capacity",
         "Return the minimum number of workers needed for the given number of jobs when each worker can complete up to capacity jobs. Jobs is a nonnegative integer and capacity is a positive integer.",
         "Верните минимальное число работников для указанного числа задач, если один работник может выполнить не более capacity задач. Число задач целое неотрицательное, capacity целое положительное.",
         """
         def solution(jobs, capacity):
             batches, remainder = divmod(jobs, capacity)
             return batches + int(remainder > 0)
         """, "remainder > 0", "remainder > 1",
         [([10, 3], 4), ([9, 3], 3), ([0, 3], 0), ([2, 3], 1)]),
    task("allowed_request", "approval_rules",
         "A request is approved when the amount is at most the requester limit, or when both a supervisor and a controller have approved it. Return a Boolean.",
         "Заявка одобряется, если сумма не превышает лимит заявителя или если её согласовали одновременно руководитель и контролёр. Верните логическое значение.",
         """
         def solution(amount, limit, supervisor, controller):
             return amount <= limit or (supervisor and controller)
         """, "supervisor and controller", "supervisor or controller",
         [([15, 10, True, False], False), ([10, 10, False, False], True), ([15, 10, True, True], True)]),
    task("cost_center_totals", "budgeting",
         "Each transaction is (cost_center, amount). Return a dictionary with the sum for each cost center, including centers whose total is zero.",
         "Каждая операция задана парой (центр затрат, сумма). Верните словарь с итогом по каждому центру, включая центры с нулевым итогом.",
         """
         def solution(transactions):
             totals = {}
             for center, amount in transactions:
                 totals[center] = totals.get(center, 0) + amount
             return totals
         """, "totals.get(center, 0) + amount", "amount",
         [([[('A', 5), ('A', -5), ('B', 2)]], {'A': 0, 'B': 2}), ([[]], {}), ([[('X', 3)]], {'X': 3})]),
    task("on_time_deliveries", "supplier_selection",
         "Each delivery is (arrival_day, promised_day). Count deliveries arriving by the promised day, including arrivals on that day.",
         "Каждая поставка задана парой (день прибытия, обещанный день). Посчитайте поставки, прибывшие к обещанному сроку, включая поставки в указанный день.",
         """
         def solution(deliveries):
             return sum(arrival <= promised for arrival, promised in deliveries)
         """, "arrival <= promised", "arrival < promised",
         [([[(4, 5), (5, 5), (6, 5)]], 2), ([[]], 0), ([[(2, 4)]], 1)]),
    task("schedule_conflicts", "project_scheduling",
         "Both bookings are half-open intervals [start, end), with start less than end. Return whether they overlap. Bookings touching only at an endpoint do not overlap.",
         "Обе брони заданы полуинтервалами [начало, конец), где начало меньше конца. Определите, пересекаются ли они. Касание только в общей границе пересечением не считается.",
         """
         def solution(first, second):
             return max(first[0], second[0]) < min(first[1], second[1])
         """, " < min", " <= min",
         [([(1, 4), (4, 8)], False), ([(1, 5), (4, 8)], True), ([(0, 2), (3, 5)], False)]),
    task("weighted_supplier_score", "supplier_selection",
         "Return the weighted average of the supplier's scores. The nonempty lists scores and weights have equal lengths. Weights are nonnegative and sum to a positive value.",
         "Верните взвешенную среднюю оценку поставщика. Непустые списки scores и weights имеют одинаковую длину. Веса неотрицательны, их сумма положительна.",
         """
         def solution(scores, weights):
             return sum(s * w for s, w in zip(scores, weights)) / sum(weights)
         """, "/ sum(weights)", "/ len(scores)",
         [([[10, 2], [3, 1]], 8), ([[5, 9], [1, 1]], 7), ([[4, 7], [0, 5]], 7)]),
    task("backlog_delta", "capacity",
         "Given the initial number of pending requests and daily pairs (received, processed_capacity), return the final backlog. Unused processing capacity cannot be carried forward. All inputs are nonnegative.",
         "По исходному числу необработанных заявок и дневным парам (поступило, мощность обработки) верните остаток. Неиспользованная мощность на следующий день не переносится. Все числа неотрицательны.",
         """
         def solution(backlog, days):
             for received, capacity in days:
                 backlog = max(0, backlog + received - capacity)
             return backlog
         """, "backlog + received - capacity", "max(0, backlog - capacity) + received",
         [([1, [(0, 5), (4, 2)]], 2), ([3, []], 3), ([5, [(1, 2)]], 4)]),
    task("escalate_risk", "approval_rules",
         "Return the codes of risks whose probability times impact is at least threshold and whose status is open. Each risk is (code, probability, impact, status). Keep input order.",
         "Верните коды открытых рисков, для которых произведение вероятности на ущерб не меньше порога threshold. Каждый риск задан четвёркой (код, вероятность, ущерб, статус). Открытый статус обозначен строкой open. Сохраните исходный порядок.",
         """
         def solution(risks, threshold):
             return [code for code, p, impact, status in risks
                     if status == 'open' and p * impact >= threshold]
         """, "p * impact", "p + impact",
         [([[('A', .5, 10, 'open'), ('B', .25, 16, 'open'), ('C', 1, 9, 'closed')], 5], ['A']), ([[], 0], []), ([[('Z', 1, 10, 'open')], 8], ['Z'])]),
    task("fill_fifo", "inventory",
         "Allocate the available nonnegative stock to orders in their existing order. Each order requests a nonnegative quantity. Return a list of quantities delivered to each order, including zeros.",
         "Распределите доступный неотрицательный запас между заказами в заданном порядке. Каждый заказ требует неотрицательное количество. Верните список выданных количеств для всех заказов, включая нули.",
         """
         def solution(stock, orders):
             filled = []
             for demand in orders:
                 quantity = min(stock, demand)
                 filled.append(quantity)
                 stock -= quantity
             return filled
         """, "min(stock, demand)", "min(stock, sum(orders))",
         [([5, [3, 4, 1]], [3, 2, 0]), ([4, [4]], [4]), ([0, [2, 0]], [0, 0])]),
    task("recent_resolutions", "capacity",
         "Count resolutions recorded in the last window days including today. A record is (day, status), and a resolution has status 'resolved'. Ignore future records. Window is positive.",
         "Посчитайте заявки со статусом resolved за последние window дней, включая сегодня. Запись задана парой (день, статус). Будущие записи пропускайте. Число дней window положительно.",
         """
         def solution(records, today, window):
             first_day = today - window + 1
             return sum(first_day <= day <= today and status == 'resolved'
                        for day, status in records)
         """, "first_day <= day <= today", "first_day <= day",
         [([[(5, 'resolved'), (6, 'resolved'), (8, 'open'), (9, 'resolved')], 8, 3], 1), ([[], 1, 1], 0), ([[(8, 'resolved')], 8, 1], 1)]),
    task("coverage_by_role", "capacity",
         "Given a list of required roles and a list of available roles, return a dictionary of positive staffing shortfalls per role. Repeated entries represent separate positions or workers.",
         "По спискам требуемых и доступных ролей верните словарь с положительным дефицитом работников по каждой роли. Повторяющиеся записи обозначают отдельные позиции или работников.",
         """
         def solution(required, available):
             from collections import Counter
             return dict(Counter(required) - Counter(available))
         """, "Counter(available)", "Counter(set(available))",
         [([['a', 'a', 'a', 'b'], ['a', 'a', 'c']], {'a': 1, 'b': 1}), ([[], ['a']], {}), ([['a', 'b'], ['a']], {'b': 1})]),
    task("delayed_milestones", "project_scheduling",
         "Each milestone is (name, due_day, completion_day). Use today as the comparison day when completion_day is None. Return, in input order, the names whose comparison day is later than the due day.",
         "Каждая веха задана тройкой (название, крайний срок, день завершения). Если день завершения равен None, сравнивайте со сроком сегодняшний день. Верните названия просроченных вех в исходном порядке.",
         """
         def solution(milestones, today):
             return [name for name, due, done in milestones
                     if (today if done is None else done) > due]
         """, "today if done is None else done", "today if not done else done",
         [([[('a', 0, 0), ('b', 1, None), ('c', 5, 6)], 3], ['b', 'c']), ([[('a', 2, 2)], 3], []), ([[], 0], [])]),
    task("highest_weighted_project", "project_scheduling",
         "Each proposal is (code, benefit, risk). Exclude proposals above max_risk. Among the rest, return the code with the greatest benefit and break ties using the lexicographically smallest code. Return None if none qualify.",
         "Каждое предложение задано тройкой (код, эффект, риск). Исключите предложения с риском выше max_risk. Из оставшихся верните код предложения с наибольшим эффектом, при равенстве выберите лексикографически наименьший код. Если ничего не подходит, верните None.",
         """
         def solution(proposals, max_risk):
             eligible = [row for row in proposals if row[2] <= max_risk]
             if not eligible:
                 return None
             return min(eligible, key=lambda row: (-row[1], row[0]))[0]
         """, "-row[1], row[0]", "row[2], row[0]",
         [([[('A', 5, 1), ('B', 7, 2), ('C', 20, 3)], 2], 'B'), ([[('B', 6, 1), ('A', 6, 1)], 1], 'A'), ([[('A', 4, 2)], 1], None)]),
    task("unique_approvals", "approval_rules",
         "Return whether an application has at least required distinct approvers after excluding the applicant. Each element of approvals is an approver ID and required is positive.",
         "Определите, набрала ли заявка не менее required различных согласующих, исключив из подсчёта самого заявителя. Список approvals содержит идентификаторы согласующих, required положительно.",
         """
         def solution(approvals, applicant, required):
             eligible = {person for person in approvals if person != applicant}
             return len(eligible) >= required
         """, "{person for person in approvals if person != applicant}", "[person for person in approvals if person != applicant]",
         [([['a', 'b', 'b'], 'a', 2], False), ([['a', 'b', 'c'], 'a', 2], True), ([[], 'a', 1], False)]),
    task("expiring_batches", "inventory",
         "Each batch is (expiry_day, quantity). Return the total quantity in batches expiring from today through today + horizon, both inclusive. Exclude batches that already expired. Horizon is nonnegative.",
         "Каждая партия задана парой (день окончания срока годности, количество). Верните количество единиц в партиях, срок годности которых истекает от сегодня до today + horizon включительно. Уже просроченные партии не учитывайте. Horizon неотрицательно.",
         """
         def solution(batches, today, horizon):
             return sum(quantity for expiry, quantity in batches
                        if today <= expiry <= today + horizon)
         """, "today <= expiry <= today + horizon", "expiry <= today + horizon",
         [([[(5, 2), (6, 4), (8, 5), (9, 6)], 6, 2], 9), ([[], 2, 0], 0), ([[(6, 4)], 6, 0], 4)]),
    task("monthly_variances", "budgeting",
         "Given two equal-length lists of planned and actual expenses, return the cumulative actual expense minus cumulative planned expense at the end of each month, in order.",
         "Даны списки плановых и фактических расходов одинаковой длины. Верните список накопленных отклонений на конец каждого месяца. Отклонение равно накопленному факту минус накопленный план.",
         """
         def solution(planned, actual):
             cumulative = 0
             result = []
             for plan, spent in zip(planned, actual):
                 cumulative += spent - plan
                 result.append(cumulative)
             return result
         """, "cumulative += spent - plan", "cumulative = spent - plan",
         [([[4, 6, 1], [6, 5, 1]], [2, 1, 1]), ([[4], [2]], [-2]), ([[], []], [])]),
    task("eligible_bid_winner", "supplier_selection",
         "Each bid is (vendor, amount, qualified). Choose the vendor on the lowest qualified bid. On equal amounts prefer the earliest bid in the input. Return None if no vendor qualifies.",
         "Каждая заявка задана тройкой (поставщик, сумма, допуск). Выберите поставщика с наименьшей суммой среди допущенных. При равенстве выберите заявку, стоящую раньше во входном списке. Если допущенных нет, верните None.",
         """
         def solution(bids):
             qualified = [bid for bid in bids if bid[2]]
             if not qualified:
                 return None
             return min(qualified, key=lambda bid: bid[1])[0]
         """, "key=lambda bid: bid[1]", "key=lambda bid: (bid[1], bid[0])",
         [([[('Z', 7, True), ('A', 7, True), ('B', 4, False)]], 'Z'), ([[('A', 3, False)]], None), ([[('B', 6, True), ('A', 7, True)]], 'B')]),
    task("deadline_order", "project_scheduling",
         "Each task is (name, due_day, priority). Return all names sorted by ascending due day, then descending priority. On a tie in both fields preserve input order.",
         "Каждая задача задана тройкой (название, крайний срок, приоритет). Верните названия в порядке увеличения срока, а при равном сроке по убыванию приоритета. При равенстве обоих полей сохраните исходный порядок.",
         """
         def solution(tasks):
             return [name for name, due, priority in
                     sorted(tasks, key=lambda row: (row[1], -row[2]))]
         """, "row[1], -row[2]", "row[1], row[2]",
         [([[('A', 2, 1), ('B', 2, 4), ('C', 1, 1), ('D', 2, 4)]], ['C', 'B', 'D', 'A']), ([[]], []), ([[('A', 1, 5)]], ['A'])]),
    task("check_policy_sequence", "approval_rules",
         "Scan events chronologically and return whether a 'release' occurs after a 'review'. Releases before the first review do not qualify. Other events are ignored.",
         "Заявка может быть выпущена после проверки. Просмотрите события в хронологическом порядке и верните, встречается ли событие release после события review. Выпуски до первой проверки не учитывайте. Прочие события пропускайте.",
         """
         def solution(events):
             reviewed = False
             for event in events:
                 if event == 'review':
                     reviewed = True
                 elif event == 'release' and reviewed:
                     return True
             return False
         """, "event == 'release' and reviewed", "event == 'release'",
         [([['release', 'review']], False), ([['review', 'note', 'release']], True), ([['review']], False)]),
    task("effective_capacity", "capacity",
         "Given the capacities for all stations in a sequential process, return the process capacity per shift. Every unit passes through every station. Return 0 for an empty list.",
         "Даны производительности всех участков последовательного процесса за смену. Верните производительность процесса. Каждая единица проходит через каждый участок. Для пустого списка верните 0.",
         """
         def solution(capacities):
             return min(capacities, default=0)
         """, "min(capacities", "max(capacities",
         [([[5, 2, 8]], 2), ([[]], 0), ([[4]], 4)]),
    task("net_present_value", "budgeting",
         "Calculate net present value. Investment is paid at time 0, and each cash flow is received at the end of the corresponding period starting with period 1. Rate is nonnegative.",
         "Рассчитайте чистую приведённую стоимость. Инвестиция производится в момент 0, денежные потоки поступают в конце соответствующего периода, начиная с периода 1. Ставка неотрицательна.",
         """
         def solution(investment, flows, rate):
             return sum(flow / (1 + rate) ** period
                        for period, flow in enumerate(flows, start=1)) - investment
         """, "enumerate(flows, start=1)", "enumerate(flows)",
         [([100, [110, 121], 0.1], 100), ([5, [3, 5], 0], 3), ([10, [], 0.25], -10)]),
    task("stock_reconciliation", "inventory",
         "Apply inventory movements (SKU, signed_quantity) to a copy of opening balances. Use zero for previously unknown SKUs. Keep zero balances and do not mutate the input dictionary.",
         "Примените движения запасов (артикул, количество со знаком) к копии начальных остатков. Для новых артикулов начинайте с нуля. Сохраняйте нулевые остатки и не меняйте входной словарь.",
         """
         def solution(balances, movements):
             result = balances.copy()
             for sku, change in movements:
                 result[sku] = result.get(sku, 0) + change
             return result
         """, "result = balances.copy()", "result = balances",
         [([{'x': 2}, [('x', -2), ('y', 3)]], {'x': 0, 'y': 3}), ([{}, [('a', 1)]], {'a': 1}), ([{'b': 1}, []], {'b': 1})]),
    task("pareto_suppliers", "supplier_selection",
         "Each supplier is (name, cost, lead_time). Return the names of undominated suppliers in input order. Another supplier dominates a supplier if it is no worse on both measures and strictly better on at least one. Minimize both measures.",
         "Поставщик задан тройкой (название, стоимость, срок поставки). Верните названия недоминируемых поставщиков в исходном порядке. Один поставщик доминирует над другим, если не хуже по обоим показателям и строго лучше хотя бы по одному. Оба показателя минимизируются.",
         """
         def solution(suppliers):
             def dominates(other_cost, other_time, cost, time):
                 return (other_cost <= cost and other_time <= time
                         and (other_cost < cost or other_time < time))
             return [name for name, cost, time in suppliers
                     if not any(dominates(c, t, cost, time) for _, c, t in suppliers)]
         """, "other_cost < cost or other_time < time", "other_cost < cost and other_time < time",
         [([[('A', 5, 3), ('B', 5, 4), ('C', 4, 5), ('D', 5, 3)]], ['A', 'C', 'D']), ([[]], []), ([[('A', 1, 1)]], ['A'])]),
    task("budget_bundle", "budgeting",
         "Given a list of indivisible project costs and benefits as pairs (cost, benefit), return the maximum total benefit within an integer budget. Each project can be selected once. Costs are positive integers and benefits nonnegative.",
         "Даны неделимые проекты в виде пар (затраты, эффект). Верните максимальный суммарный эффект при целом бюджете. Каждый проект можно выбрать один раз. Затраты целые положительные, эффект неотрицательный.",
         """
         def solution(projects, budget):
             best = [0] * (budget + 1)
             for cost, benefit in projects:
                 for available in range(budget, cost - 1, -1):
                     best[available] = max(best[available], best[available - cost] + benefit)
             return best[budget]
         """, "range(budget, cost - 1, -1)", "range(cost, budget + 1)",
         [([[(2, 5), (3, 6), (4, 8)], 4], 8), ([[(2, 5), (3, 6)], 5], 11), ([[(2, 5)], 0], 0), ([[], 5], 0)]),
    task("inventory_by_age", "inventory",
         "Given one row (arrival_day, quantity) per batch, fill demand from oldest batches first. Return the quantities taken from each batch in the original row order. For equal arrival days use the input order. Quantities and demand are nonnegative.",
         "Для каждой партии даны день поступления и количество. Удовлетворите спрос начиная с самых старых партий. Верните выданные количества в исходном порядке строк. При одинаковых днях поступления используйте входной порядок. Количества и спрос неотрицательны.",
         """
         def solution(batches, demand):
             taken = [0] * len(batches)
             for index in sorted(range(len(batches)), key=lambda i: batches[i][0]):
                 quantity = min(demand, batches[index][1])
                 taken[index] = quantity
                 demand -= quantity
             return taken
         """, "key=lambda i: batches[i][0]", "key=lambda i: -batches[i][0]",
         [([[(3, 2), (1, 4), (1, 4)], 5], [0, 4, 1]), ([[], 2], []), ([[(1, 2), (2, 1)], 10], [2, 1])]),
    task("deadline_dependencies", "project_scheduling",
         "Given task durations and predecessor lists for an acyclic project, return the earliest finish time of the target task. All tasks may start at time 0 except that each waits for every predecessor. The dictionaries cover every task.",
         "Даны длительности задач и списки предшественников для проекта без циклов. Верните самое раннее время окончания целевой задачи. Все задачи могут стартовать в момент 0, если завершены все их предшественники. Словари содержат все задачи.",
         """
         def solution(durations, predecessors, target):
             from functools import cache
             @cache
             def finish(task):
                 ready = max((finish(p) for p in predecessors[task]), default=0)
                 return ready + durations[task]
             return finish(target)
         """, "max((finish(p)", "min((finish(p)",
         [([{'a': 2, 'b': 3, 'c': 4, 'd': 2}, {'a': [], 'b': ['a'], 'c': [], 'd': ['b', 'c']}, 'd'], 7),
          ([{'a': 3}, {'a': []}, 'a'], 3), ([{'a': 2, 'b': 3}, {'a': [], 'b': ['a']}, 'b'], 5)]),
    task("parallel_workload", "capacity",
         "Each job is a half-open interval [start, end), with start less than end. Return the maximum number of concurrent jobs. When one job ends at the instant another starts, they are never concurrent. Return 0 for no jobs.",
         "Каждая работа задана полуинтервалом [начало, конец), где начало меньше конца. Верните максимальное число одновременных работ. Работа, закончившаяся в момент начала другой, с ней не совпадает. Для пустого списка верните 0.",
         """
         def solution(jobs):
             events = [(start, 1) for start, _ in jobs] + [(end, -1) for _, end in jobs]
             active = peak = 0
             for _, change in sorted(events):
                 active += change
                 peak = max(peak, active)
             return peak
         """, "in sorted(events)", "in sorted(events, key=lambda e: (e[0], -e[1]))",
         [([[(0, 3), (1, 3), (3, 6)]], 2), ([[(0, 1), (1, 2)]], 1), ([[]], 0)]),
    task("minimum_qualification", "supplier_selection",
         "A supplier qualifies if its score in every required criterion meets or exceeds the specified minimum. An omitted criterion fails. Return the qualifying names in the input dictionary's iteration order. All minimums are positive.",
         "Поставщик проходит отбор, если его оценка по каждому обязательному критерию достигает заданного минимума. Отсутствие оценки считается невыполнением критерия. Верните названия прошедших поставщиков в порядке входного словаря. Все минимумы положительны.",
         """
         def solution(scores, minimums):
             return [name for name, record in scores.items()
                     if all(record.get(k, 0) >= v for k, v in minimums.items())]
         """, "if all(", "if any(",
         [([{'a': {'q': 7}, 'b': {'q': 5, 't': 7}}, {'q': 5, 't': 7}], ['b']), ([{'a': {}}, {}], ['a']), ([{}, {'t': 3}], [])]),
    task("budget_reallocation", "budgeting",
         "Given starting allocations and a sequence of transfers (source, destination, amount), apply the transfers in order. Skip any transfer whose source then has less than the requested amount. Return updated allocations in a new dictionary. Names exist and source differs from destination.",
         "Даны начальные бюджеты и последовательность переводов (источник, получатель, сумма). Примените переводы по очереди. Пропускайте перевод, если у источника на тот момент меньше запрошенной суммы. Верните обновлённые бюджеты в новом словаре. Все названия существуют, источник и получатель различны.",
         """
         def solution(allocations, transfers):
             result = allocations.copy()
             for source, destination, amount in transfers:
                 if result[source] >= amount:
                     result[source] -= amount
                     result[destination] += amount
             return result
         """, "if result[source] >= amount:", "if allocations[source] >= amount:",
         [([{'a': 5, 'b': 0, 'c': 1}, [('a', 'b', 5), ('b', 'c', 4)]], {'a': 0, 'b': 1, 'c': 5}),
          ([{'a': 5, 'b': 0}, [('a', 'b', 6)]], {'a': 5, 'b': 0}), ([{}, []], {})]),
    task("sliding_demand", "inventory",
         "Given daily sales and an integer window between 1 and the number of days, return the largest total sales over any run of exactly window consecutive days. Sales may be negative because of returns.",
         "По дневным продажам верните наибольшие суммарные продажи за любые ровно window дней подряд. Целое window лежит от 1 до числа дней. Продажи могут быть отрицательными из-за возвратов.",
         """
         def solution(sales, window):
             total = best = sum(sales[:window])
             for end in range(window, len(sales)):
                 total += sales[end] - sales[end - window]
                 best = max(best, total)
             return best
         """, "sales[end - window]", "sales[end - window + 1]",
         [([[4, -5, 1, 7], 2], 8), ([[-3, -2, -7], 2], -5), ([[4, 5], 2], 9)]),
    task("business_day_completion", "project_scheduling",
         "Days are numbered from 0, and day 0 is Monday. Starting on the day after start, return the day when n working days have elapsed. Working days are Monday through Friday and holidays are also skipped. If n is zero return start.",
         "Дни нумеруются с 0, день 0 — понедельник. Начиная со дня после start, найдите день, на который придётся n-й рабочий день. Рабочие дни идут с понедельника по пятницу, праздники также пропускаются. Если n равно нулю, верните start.",
         """
         def solution(start, n, holidays):
             day = start
             holidays = set(holidays)
             while n > 0:
                 day += 1
                 if day % 7 < 5 and day not in holidays:
                     n -= 1
             return day
         """, "day % 7 < 5 and day not in holidays", "day % 7 < 5 or day not in holidays",
         [([4, 2, [7]], 9), ([3, 1, []], 4), ([4, 0, []], 4)]),
    task("supplier_median_delay", "supplier_selection",
         "Return the median delay across deliveries, where each entry is (planned, actual) and delay is actual minus planned. Include early deliveries as negative values. For an even sample average the two middle values. Return None if empty.",
         "Верните медианную задержку по поставкам. Каждая запись задана парой (план, факт), задержка равна факту минус план. Ранние поставки учитывайте с отрицательным знаком. Для чётного числа поставок усредните два средних значения. Для пустого списка верните None.",
         """
         def solution(deliveries):
             delays = sorted(actual - planned for planned, actual in deliveries)
             n = len(delays)
             if n == 0:
                 return None
             return (delays[(n - 1) // 2] + delays[n // 2]) / 2
         """, "delays[(n - 1) // 2]", "delays[n // 2]",
         [([[(5, 3), (2, 6)]], 1), ([[(1, 6), (2, 3), (3, 3)]], 1), ([[]], None)]),
    task("escalation_chain", "approval_rules",
         "Given a mapping from a person to their immediate manager and two distinct people, return whether target is in person's management chain. Stop on missing links or repeated IDs. An ID is in the chain if encountered as a manager.",
         "По отображению сотрудника в его непосредственного руководителя определите, входит ли target в цепочку руководителей person. Идентификаторы person и target различны. Остановитесь при отсутствии ссылки или повторе идентификатора. Руководитель входит в цепочку, если встретился при обходе.",
         """
         def solution(managers, person, target):
             seen = set()
             while person in managers and person not in seen:
                 seen.add(person)
                 person = managers[person]
                 if person == target:
                     return True
             return False
         """, "if person == target:", "if managers.get(person) == target:",
         [([{'a': 'b', 'b': 'c'}, 'a', 'c'], True), ([{'a': 'b', 'b': 'a'}, 'a', 'z'], False), ([{'a': 'b'}, 'a', 'b'], True), ([{}, 'a', 'b'], False)]),
    task("margin_leader", "budgeting",
         "For each product (name, revenue, variable_cost) with positive revenue, compute (revenue - variable_cost) / revenue. Return the name with the greatest ratio, preserving input order for ties. Products with zero revenue are ignored. Return None if no product qualifies.",
         "Для каждого товара (название, выручка, переменные затраты) с положительной выручкой посчитайте (выручка − переменные затраты) / выручка. Верните название товара с наибольшей долей, при равенстве сохраните входной порядок. Пропускайте товары с нулевой выручкой. Если подходящих товаров нет, верните None.",
         """
         def solution(products):
             eligible = [row for row in products if row[1] > 0]
             if not eligible:
                 return None
             return max(eligible, key=lambda row: (row[1] - row[2]) / row[1])[0]
         """, "(row[1] - row[2]) / row[1]", "row[1] - row[2]",
         [([[('A', 100, 80), ('B', 20, 10), ('C', 0, 0)]], 'B'), ([[('B', 10, 5), ('A', 10, 5)]], 'B'), ([[]], None)]),
    task("employees_within_hours", "capacity",
         "Each shift record is (employee, minutes). Return the employees whose total minutes are at most the limit, ordered by when each employee first appears. Include only employees appearing in the records.",
         "Запись о смене задана парой (работник, минуты). Верните работников, чьё суммарное время не превышает лимит, в порядке первого появления. Учитывайте только работников, встречающихся в записях.",
         """
         def solution(shifts, limit):
             totals = {}
             for employee, minutes in shifts:
                 totals[employee] = totals.get(employee, 0) + minutes
             return [employee for employee, time in totals.items() if time <= limit]
         """, "totals.items()", "sorted(totals.items())",
         [([[('B', 3), ('A', 2), ('B', 1), ('C', 5)], 4], ['B', 'A']), ([[], 1], []), ([[('A', 2), ('A', 3)], 3], [])]),
    task("mean_review_duration", "approval_rules",
         "Each review is (opened_day, closed_day). A None end means the review is still open. Return the average duration of completed reviews, including reviews closed on the same day. Return None when no review is complete.",
         "Каждая проверка задана парой (день открытия, день закрытия). None означает, что проверка продолжается. Верните среднюю длительность завершённых проверок, включая закрытые в тот же день. Если завершённых проверок нет, верните None.",
         """
         def solution(reviews):
             durations = [end - start for start, end in reviews if end is not None]
             return sum(durations) / len(durations) if durations else None
         """, "if end is not None]", "if end is not None and end != start]",
         [([[(1, 1), (0, 4), (1, None)]], 2), ([[(0, None)]], None), ([[(1, 4)]], 3)]),
    task("handling_priority", "supplier_selection",
         "Each delivery is (order_id, defect_count, late_days). Order every ID by descending defects, then descending lateness, then ascending ID. Return the ordered IDs.",
         "Каждая поставка задана тройкой (идентификатор заказа, число дефектов, дни просрочки). Упорядочите идентификаторы по убыванию числа дефектов, затем по убыванию просрочки, затем по возрастанию идентификатора. Верните полученный список.",
         """
         def solution(deliveries):
             return [d[0] for d in sorted(deliveries, key=lambda d: (-d[1], -d[2], d[0]))]
         """, "(-d[1], -d[2], d[0])", "(-d[1], d[2], d[0])",
         [([[(4, 2, 1), (2, 2, 5), (1, 2, 5), (3, 1, 8)]], [1, 2, 4, 3]), ([[]], []), ([[(1, 0, 0)]], [1])]),
    task("earliest_full_delivery", "inventory",
         "Each incoming shipment is (day, quantity). Starting from on_hand stock, return the first day on which stock reaches at least demand. Use day 0 if stock is already sufficient, and None if even all shipments are insufficient. Shipment days are positive and quantities nonnegative.",
         "Каждая входящая поставка задана парой (день, количество). Начиная с запаса on_hand, верните первый день, когда запас достигнет demand. Если запаса уже достаточно, верните день 0, если всех поставок недостаточно, верните None. Дни поставок положительны, количества неотрицательны.",
         """
         def solution(on_hand, demand, shipments):
             if on_hand >= demand:
                 return 0
             for day, quantity in sorted(shipments):
                 on_hand += quantity
                 if on_hand >= demand:
                     return day
             return None
         """, "in sorted(shipments)", "in shipments",
         [([1, 7, [(5, 5), (3, 3), (4, 3)]], 4), ([7, 7, []], 0), ([1, 8, [(2, 6)]], None)]),
    task("minimum_room_reuse", "project_scheduling",
         "Given half-open meeting intervals [start, end) with start less than end, return the maximum count of meetings that can be held in one room. Meetings can touch at endpoints. Input order is arbitrary.",
         "Даны интервалы встреч [начало, конец), где начало меньше конца. Верните максимальное число встреч, которые можно провести в одной комнате. Встречи могут соприкасаться границами. Входной порядок произвольный.",
         """
         def solution(meetings):
             end_of_last = None
             count = 0
             for start, end in sorted(meetings, key=lambda m: m[1]):
                 if end_of_last is None or start >= end_of_last:
                     end_of_last = end
                     count += 1
             return count
         """, "key=lambda m: m[1]", "key=lambda m: m[0]",
         [([[(0, 8), (2, 4), (4, 6), (6, 8)]], 3), ([[(0, 1), (1, 2)]], 2), ([[]], 0)]),
    task("acceptable_response_time", "capacity",
         "Return the nearest-rank 90th percentile response time. Sort the times and use one-based rank ceil(0.9 * n). Return None for no observations.",
         "Верните 90-й процентиль длительности ответа методом ближайшего ранга. Отсортируйте длительности и возьмите элемент с рангом ceil(0.9 * n), считая от единицы. Если наблюдений нет, верните None.",
         """
         def solution(times):
             if not times:
                 return None
             rank = (9 * len(times) + 9) // 10
             return sorted(times)[rank - 1]
         """, "(9 * len(times) + 9) // 10", "max(1, (9 * len(times)) // 10)",
         [([[2, 1]], 2), ([[100, 9, 8, 7, 6, 5, 4, 3, 2, 1]], 9), ([[]], None)]),
    task("offer_confidence", "supplier_selection",
         "One supplier is strictly preferable to another when its failure probability is at most the risk limit and its expected cost is lower, or when its probability is within the limit and the other supplier's exceeds it. Return whether the first supplier is strictly preferable. Each supplier is (expected_cost, failure_probability).",
         "Первый поставщик строго предпочтительнее второго, если вероятность его отказа не превышает лимит риска и его ожидаемые затраты ниже, или если вероятность его отказа в пределах лимита, а у второго выше лимита. Верните, предпочтительнее ли первый. Поставщик задан парой (ожидаемые затраты, вероятность отказа).",
         """
         def solution(first, second, limit):
             return first[1] <= limit and (first[0] < second[0] or second[1] > limit)
         """, "first[1] <= limit and", "first[1] <= limit or",
         [([(12, .1), (10, .1), .2], False), ([(12, .1), (10, .3), .2], True), ([(8, .3), (10, .1), .2], False), ([(9, .2), (10, .1), .2], True)]),
    task("sensible_reapproval", "approval_rules",
         "A budget change requires reapproval if the absolute increase or decrease is at least threshold and the resulting department budget is above exempt_limit. Return whether reapproval is required. Threshold is positive.",
         "Изменение бюджета требует повторного согласования, если абсолютная величина увеличения или уменьшения не меньше threshold, а новый бюджет подразделения выше exempt_limit. Определите, требуется ли согласование. Порог threshold положителен.",
         """
         def solution(previous, current, threshold, exempt_limit):
             return abs(current - previous) >= threshold and current > exempt_limit
         """, "abs(current - previous)", "(current - previous)",
         [([110, 80, 20, 60], True), ([80, 100, 20, 100], False), ([80, 100, 20, 90], True), ([96, 95, 10, 50], False)]),
    task("usable_budget_reserve", "budgeting",
         "Return the smallest reserve that keeps cash nonnegative at the end of every period when starting from that reserve. Cash changes are applied in chronological order and can be positive or negative. Return 0 if no reserve is required.",
         "Верните минимальный резерв, который обеспечивает неотрицательный остаток денежных средств в конце каждого периода. Изменения денежных средств применяются по времени и могут быть положительными или отрицательными. Если резерв не нужен, верните 0.",
         """
         def solution(cash_changes):
             cash = lowest = 0
             for change in cash_changes:
                 cash += change
                 lowest = min(lowest, cash)
             return -lowest
         """, "return -lowest", "return max(0, -cash)",
         [([[-5, 3, -4, 8]], 6), ([[3, -2, 1]], 0), ([[]], 0), ([[-5]], 5)]),
    task("reorder_trigger", "inventory",
         "Given inventory positions (SKU, on_hand, in_transit, backorders) and reorder levels by SKU, return all skus where on_hand plus in_transit minus backorders is strictly below the level, in input order. Every SKU has a level.",
         "Даны складские позиции (артикул, остаток, в пути, неудовлетворённые заказы) и пороги пополнения по артикулам. Верните в исходном порядке артикулы, для которых остаток плюс товар в пути минус неудовлетворённые заказы строго ниже порога. Порог есть для каждого артикула.",
         """
         def solution(positions, levels):
             return [sku for sku, stock, transit, backorders in positions
                     if stock + transit - backorders < levels[sku]]
         """, "stock + transit - backorders", "stock - backorders",
         [([[('A', 2, 3, 1), ('B', 6, 0, 4)], {'A': 4, 'B': 3}], ['B']), ([[], {}], []), ([[('Z', 1, 0, 0)], {'Z': 2}], ['Z'])]),
]
