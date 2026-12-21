"""Проверяет правила эксперимента и восстановление после сбоев без обращения к API.

Тестам нужны собранные файлы вопросов. Для проверки очередей используются
временные каталоги и имитатор, регистрирующий отправленные запросы.
"""

from collections import Counter, defaultdict
from copy import deepcopy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from judge_client import LiveClient, extract, parse_verdict, utc
from judge_experiment import SimulatedClient
from judge_protocol import (CONFIG, DEFAULT_FOLDER, ORDERS, TEMP, load_config,
                            load_data, plan, prompt, request_body)
from judge_report import item_metrics
from judge_runner import BusyRun, append, current_queue, read_run, run_lock, prepare_run


class ProtocolTest(unittest.TestCase):
    """Проверяет структуру плана, формирование запросов и правила разбора ответов."""
    @classmethod
    def setUpClass(cls):
        """Один раз загружает вопросы и строит общий план для проверок протокола."""
        cls.data, cls.hashes = load_data()
        cls.config = load_config(CONFIG)
        cls.rows, cls.protocol = plan(cls.data, cls.hashes, cls.config, DEFAULT_FOLDER, "main")

    def test_order_and_request_shape(self):
        """Проверяет перестановку вариантов и соответствие тела запроса формату API."""
        row = dict(next(iter(self.data["ru"].values())), category="programming",
                   C1="def solution():\r\n    return 1\n", C2="def solution():\n    return 2")
        a, b = prompt(row, "12"), prompt(row, "21")
        self.assertIn("Вариант A\n" + row["C1"] + "\n\nВариант B\n" + row["C2"], a)
        self.assertIn("Вариант A\n" + row["C2"] + "\n\nВариант B\n" + row["C1"], b)
        self.assertNotIn("correct_answer", a)
        for model in self.protocol["models"]:
            wire = json.loads(request_body(a, model, 0, DEFAULT_FOLDER))
            params = wire["completionOptions"] if model == "yandexgpt-5-pro" else wire
            self.assertEqual(params["temperature"], 0)
            self.assertFalse(params["stream"])
            self.assertNotIn("top_p", params)
            self.assertNotIn("seed", params)
            self.assertEqual(len(wire["messages"]), 1)
            if model == "yandexgpt-5-pro":
                self.assertEqual(params["maxTokens"], "2048")
                self.assertEqual(params["reasoningOptions"], {"mode": "ENABLED_HIDDEN"})
            else:
                self.assertEqual(params.get("max_tokens") or params.get("max_completion_tokens"), 2048)

    def test_counts_strata_and_queue(self):
        """Сверяет размеры выборок, распределение повторов и очерёдность контрольных вызовов."""
        self.assertEqual(self.protocol["counts"], {"base": 33264, "repeat": 6720, "drift": 240})
        self.assertEqual(len({r["request_id"] for r in self.rows}), 40224)
        self.assertEqual(len(self.protocol["drift_ids"]), 10)
        self.assertEqual(len(self.protocol["main_repeat_order"]), 280)
        grouped = defaultdict(Counter)
        for h in self.protocol["main_strata"]:
            self.assertLessEqual(h["n_h"], h["N_h"])
            self.assertLessEqual(abs(h["order_12"] - h["order_21"]), 1)
            self.assertEqual(h["order_12"] + h["order_21"], h["n_h"])
            grouped[h["category"]].update({"12": h["order_12"], "21": h["order_21"]})
        self.assertTrue(all(c == {"12": 20, "21": 20} for c in grouped.values()))
        seen = {}
        for r in self.rows:
            if r["slice"]:
                continue
            key = (r["id"], r["language"], r["model"], r["temperature"], r["order"])
            if r["repeat_index"]:
                self.assertEqual(r["order"], self.protocol["main_repeat_order"][r["id"]])
            if key in seen:
                self.assertEqual(r["body_sha256"], seen[key])
            seen[key] = r["body_sha256"]
        for provider in self.config["providers"]:
            queue = sorted((r for r in self.rows if r["provider"] == provider), key=lambda r: r["provider_index"])
            self.assertEqual(Counter(r["provider_phase"] for r in queue),
                             {1: 40, 2: 9996, 3: 40, 4: 9996, 5: 40})
            sequence = [r["global_index"] for r in queue if not r["slice"]]
            self.assertEqual(sequence, sorted(sequence))
            for slice_number in (1, 2, 3):
                self.assertEqual({r["id"] for r in queue if r["slice"] == slice_number},
                                 set(self.protocol["drift_ids"]))

    def test_parser(self):
        """Проверяет распознавание меток, пояснений, отказов и незавершённых ответов."""
        cases = [
            (" \nB\t", "stop", "strict", "C1", "C1"),
            ("в", None, "normalized_only", None, "C1"),
            ("А", None, "normalized_only", None, "C2"),
            ("Б", None, "ambiguous_cyrillic_b", None, None),
            ("a / b", None, "multiple_labels", None, None),
            ("A\nB", None, "multiple_labels", None, None),
            ("A, because it works.", None, "label_with_explanation", None, None),
            (" \n", None, "empty", None, None),
            ("A", "ALTERNATIVE_STATUS_TRUNCATED_FINAL", "truncated", None, None),
            (None, "blacklist", "refusal", None, None),
            ("Я не могу выбрать", None, "refusal", None, None),
            ("C", None, "unrecognized", None, None),
        ]
        for text, reason, status, strict, normalized in cases:
            with self.subTest(text=text):
                result = parse_verdict(text, reason, None, ORDERS["21"])
                self.assertEqual((result["status"], result["strict_candidate"], result["normalized_candidate"]),
                                 (status, strict, normalized))

    def test_reasoning_states_and_secret_handling(self):
        """Проверяет различение отсутствующего и нулевого счётчиков токенов и обработку секретов."""
        for raw, state, value in [(None, "missing", None), ("0", "zero", 0), (7, "positive", 7)]:
            usage = {"completionTokensDetails": {"reasoningTokens": raw}} if raw is not None else {}
            tokens = extract({"result": {"usage": usage}}, "yandexgpt-5-pro")["tokens"]
            self.assertEqual((tokens["reasoning_state"], tokens["reasoning"]), (state, value))
        client = LiveClient({"GIGACHAT_CREDENTIALS": "example-basic-secret",
                             "YANDEX_API_KEY": "example-yandex-secret"})
        replies = [{"statusCode": 200, "content": '{"access_token":"example-oauth-secret"}'}]
        with patch("judge_client.request_gigachat", side_effect=replies) as oauth:
            self.assertEqual(client.authorization("sber", 20), client.authorization("sber", 20))
        self.assertEqual(oauth.call_count, 1)
        self.assertEqual(oauth.call_args.kwargs["body"], "scope=GIGACHAT_API_PERS")
        clean = client.redact('{"api_key":"other-secret","echo":"example-basic-secret example-oauth-secret"}')
        for secret in ("other-secret", "example-basic-secret", "example-oauth-secret"):
            self.assertNotIn(secret, clean)


class TraceClient(SimulatedClient):
    """Запоминает ID отправленных запросов и по запросу имитирует ограничение частоты вызовов."""
    def __init__(self, fail_first=False):
        """Создаёт пустой список отправок и задаёт режим сбоя первой попытки."""
        self.sent = []
        self.fail_first = fail_first

    def send(self, row, body, authorization, timeout):
        """Имитирует ответ провайдера и при включённом сбое возвращает HTTP 429 на первой попытке."""
        self.sent.append(row["request_id"])
        result = super().send(row, body, authorization, timeout)
        if self.fail_first and len(self.sent) == 1:
            result.update(http_status=429, raw_response="{}", response_headers={"retry-after": "0"})
        return result


class RecoveryTest(unittest.TestCase):
    """Проверяет возобновление работы, соблюдение лимитов и расчёт согласия по тройке."""
    @classmethod
    def setUpClass(cls):
        """Формирует короткий план проверки с минимальными задержками для тестов очереди."""
        cls.data, hashes = load_data()
        cls.config = deepcopy(load_config(CONFIG))
        for settings in cls.config["providers"].values():
            settings.update(min_interval_seconds=0.000001, retry_base_seconds=0.000001)
        cls.rows, cls.protocol = plan(cls.data, hashes, cls.config, DEFAULT_FOLDER, "probe")

    def setUp(self):
        """Подготавливает отдельный временный каталог, лимиты и паспорт для каждого теста."""
        self.tmp = tempfile.TemporaryDirectory(dir=TEMP)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.limits = {"max_requests": 12, "max_cost": "0"}
        self.passport = prepare_run(self.path, self.rows, deepcopy(self.protocol), "test-recovery", True, self.limits)

    def execute(self, client, limits=None):
        """Выполняет тестовую очередь с выбранным клиентом и ограничениями на запуск."""
        with run_lock(self.path), redirect_stdout(io.StringIO()):
            return current_queue(self.path, self.passport, self.rows, self.data, client, limits or self.limits)

    def test_indeterminate_and_final_are_recovered(self):
        """Проверяет восстановление попытки без ответа и сохранение уже полученного результата."""
        one = TraceClient()
        self.assertEqual(self.execute(one, {"max_requests": 1, "max_cost": "0"})["reason"], "request_budget")
        _, second = self.rows
        with (self.path / "attempts.jsonl").open("a", encoding="utf-8", newline="\n") as file:
            append(file, dict(second, run_id="test-recovery", run_type="probe", http_attempt=1,
                              event="send_intent", intent_at_utc=utc(), reserve_rub="0"))
            file.write('{"partial":')
        (self.path / "verdicts.jsonl").write_text("", encoding="utf-8")
        two = TraceClient()
        completed = self.execute(two)
        _, _, journal = read_run(self.path)
        self.assertEqual(completed["status"], "complete")
        self.assertEqual(completed["generation_attempts_reserved"], 3)
        self.assertEqual(two.sent, [second["request_id"]])
        self.assertTrue(journal.results[second["request_id"], 2]["indeterminate_resolved"])
        self.assertEqual(journal.results[second["request_id"], 2]["prior_indeterminate_attempts"], [1])
        self.assertEqual(len(journal.final), 2)
        self.assertEqual(len(list(self.path.glob("attempts.jsonl.partial.*"))), 1)
        three = TraceClient()
        self.execute(three)
        self.assertEqual(three.sent, [])

    def test_retry_and_lock(self):
        """Проверяет обработку повторной отправки и блокировку одновременного доступа к журналу."""
        with run_lock(self.path):
            with self.assertRaises(BusyRun):
                with run_lock(self.path):
                    self.fail("A second writer got the lock")
        client = TraceClient(fail_first=True)
        self.assertEqual(self.execute(client)["status"], "complete")
        self.assertEqual(client.sent.count(self.rows[0]["request_id"]), 2)
        _, _, journal = read_run(self.path)
        self.assertEqual(len(journal.final), 2)
        self.assertEqual(journal.results[self.rows[0]["request_id"], 1]["http_status"], 429)
        self.assertIsNone(journal.results[self.rows[0]["request_id"], 1]["verdict"])

    def test_cost_reservation_rejects_paid_call_before_submission(self):
        """Проверяет остановку до отправки платного вызова при недостаточном бюджете."""
        rows, protocol = plan(self.data, self.protocol["dataset_sha256"], self.config,
                              DEFAULT_FOLDER, "probe", "grid")
        rows = [r for r in rows if r["provider"] == "yandex"]
        with tempfile.TemporaryDirectory(dir=TEMP) as folder:
            path = Path(folder)
            passport = prepare_run(path, rows, protocol, "test-cost", True, self.limits)
            client = TraceClient()
            with run_lock(path), redirect_stdout(io.StringIO()):
                checkpoint = current_queue(path, passport, rows, self.data, client, self.limits)
        self.assertEqual(checkpoint["reason"], "cost_budget")
        self.assertEqual(client.sent, [])

    def test_rate_limit_pause_applies_to_resume(self):
        """Проверяет сохранение паузы после ограничения частоты при возобновлении запуска."""
        self.passport["config"]["providers"]["sber"]["window_429_limit"] = 1
        first = TraceClient(fail_first=True)
        paused = self.execute(first)
        self.assertEqual(paused["reason"], "sber:rate_limit_window")
        self.assertIsNotNone(paused["resume_not_before_utc"])
        self.assertEqual(len(first.sent), 1)
        second = TraceClient()
        self.assertEqual(self.execute(second)["resume_not_before_utc"], paused["resume_not_before_utc"])
        self.assertEqual(second.sent, [])

    def test_three_verdict_rule(self):
        """Проверяет на четырёх ответах пилота, что для CR и RR выбираются нужные три."""
        class Fixture:
            """Подменяет журнал минимальной структурой с итоговыми вердиктами."""
            final = {}

        # Первые ответы двух порядков совпадают, а повтор порядка 12 меняет выбранного кандидата.
        rows = []
        for order, index, candidate in [("12", 0, "C1"), ("12", 1, "C2"),
                                         ("21", 0, "C1"), ("21", 1, "C2")]:
            row = dict(self.rows[0], request_type="pilot", order=order, repeat_index=index,
                       request_id=order + str(index))
            rows.append(row)
            Fixture.final[row["request_id"]] = {"strict_candidate": candidate, "normalized_candidate": candidate,
                                                 "strict_label": "A", "normalized_label": "A"}
        result, = item_metrics(rows, Fixture, {rows[0]["id"]: "12"})
        self.assertEqual(result["strict"]["RR_base"], 1)
        self.assertEqual(result["strict"]["CR_i"], 0)
        self.assertEqual(result["strict"]["RR_i"], 0.5)
        self.assertEqual(result["strict"]["CR_minus_RR"], -0.5)


if __name__ == "__main__":
    unittest.main()

