import os
import time
import logging
import sys
from datetime import datetime
from web3 import Web3, exceptions
from dotenv import load_dotenv
import requests
import json
import math
from typing import List
from concurrent.futures import ThreadPoolExecutor, as_completed

# Исправление кодировки для Windows
sys.stdout.reconfigure(encoding='utf-8') if hasattr(sys.stdout, 'reconfigure') else None

# Глобальный сетевой таймаут
import socket
socket.setdefaulttimeout(60)

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('arbitrage_bot.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)

# Загрузка переменных окружения
load_dotenv()

# ======================================================================
# КОНФИГУРАЦИЯ - НАСТРОЙТЕ ЭТИ ПАРАМЕТРЫ ДЛЯ ОПТИМАЛЬНОЙ РАБОТЫ
# ======================================================================

# Обновленный список RPC-серверов (можно переопределить через переменную окружения RPC_URLS)
DEFAULT_RPC_URLS = [
    "https://polygon.llamarpc.com",
    "https://polygon.rpc.blxrbdn.com",
    "https://polygon-mainnet.public.blastapi.io",
    "https://polygon.blockpi.network/v1/rpc/public",
    "https://rpc.ankr.com/polygon",
    "https://polygon-rpc.com",
]

def parse_env_rpc_urls() -> List[str]:
    env_val = os.getenv("RPC_URLS", "").strip()
    if not env_val:
        return DEFAULT_RPC_URLS
    # поддержка разделения запятой или пробелами/переносами
    parts = [p.strip() for p in env_val.replace("\n", ",").replace(" ", ",").split(",") if p.strip()]
    # Уникальные с сохранением порядка
    seen = set()
    result = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            result.append(p)
    return result or DEFAULT_RPC_URLS

RPC_URLS = parse_env_rpc_urls()
# ======================================================================
# ОСНОВНЫЕ ФУНКЦИИ БОТА
# ======================================================================

# Минимальные запасные ABI (используются при недоступности файлов или внешних источников)
BACKUP_ERC20_ABI = [
    {"constant": True, "inputs": [], "name": "decimals", "outputs": [{"name": "", "type": "uint8"}], "stateMutability": "view", "type": "function"},
    {"constant": True, "inputs": [{"name": "owner", "type": "address"}], "name": "balanceOf", "outputs": [{"name": "", "type": "uint256"}], "stateMutability": "view", "type": "function"},
    {"constant": True, "inputs": [{"name": "owner", "type": "address"}, {"name": "spender", "type": "address"}], "name": "allowance", "outputs": [{"name": "", "type": "uint256"}], "stateMutability": "view", "type": "function"},
    {"constant": False, "inputs": [{"name": "spender", "type": "address"}, {"name": "value", "type": "uint256"}], "name": "approve", "outputs": [{"name": "", "type": "bool"}], "stateMutability": "nonpayable", "type": "function"},
]

BACKUP_ROUTER_ABI = [
    {"inputs": [{"internalType": "uint256", "name": "amountIn", "type": "uint256"}, {"internalType": "address[]", "name": "path", "type": "address[]"}], "name": "getAmountsOut", "outputs": [{"internalType": "uint256[]", "name": "amounts", "type": "uint256[]"}], "stateMutability": "view", "type": "function"},
    {"inputs": [
        {"internalType": "uint256", "name": "amountIn", "type": "uint256"},
        {"internalType": "uint256", "name": "amountOutMin", "type": "uint256"},
        {"internalType": "address[]", "name": "path", "type": "address[]"},
        {"internalType": "address", "name": "to", "type": "address"},
        {"internalType": "uint256", "name": "deadline", "type": "uint256"}
    ], "name": "swapExactTokensForTokens", "outputs": [{"internalType": "uint256[]", "name": "amounts", "type": "uint256[]"}], "stateMutability": "nonpayable", "type": "function"},
]

BACKUP_FACTORY_ABI = [
    {"constant": True, "inputs": [{"name": "tokenA", "type": "address"}, {"name": "tokenB", "type": "address"}], "name": "getPair", "outputs": [{"name": "pair", "type": "address"}], "payable": False, "stateMutability": "view", "type": "function"},
]

# Адреса токенов для Polygon
TOKENS = {
    "WPOL": "0x0d500B1d8E8eF31E21C99d1Db9A6444d3ADf1270",
    "USDC": "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174",
    "WETH": "0x7ceB23fD6bC0adD59E62ac25578270cFf1b9f619",
    "SUSHI": "0x0b3F868E0BE5597D5DB7fEB59E1CADBb0fdDa50a",
    "LINK": "0x53E0bca35eC356BD5ddDFebbD1Fc0fD03FaBad39",
    "GHST": "0x385Eeac5cB85A38A9a07A70c73e0a3271CfB54A7",
    "CRV": "0x172370d5Cd63279eFa6d502DAB29171933a610AF",
    "WBTC": "0x1BFD67037B42Cf73acF2047067bd4F2C47D9BfD6",
    "AVAX": "0x2C89bbc92BD86F8075d1DEcc58C7F4E0107f286b",
    "SHIB": "0x6f8a06447Ff6FcF75d803135a7de15CE88C1d4ec",
    "UNI": "0xb33EaAd8d922B1083446DC23f610c2567fB5180f",
    "LDO": "0xC3C7d422809852031b44ab29EEC9F1EfF2A58756",
    "MANA": "0xA1c57f48F0Deb89f569dFbE6E2B7f46D33606fD4",
    "USDT": "0xc2132D05D31c914a87C6611C10748AEb04B58e8F",
    "DAI": "0x8f3Cf7ad23Cd3CaDbD9735AFf958023239c6A063"
}

# Привести адреса к правильному формату
for token in TOKENS:
    TOKENS[token] = Web3.to_checksum_address(TOKENS[token])

# Конфигурация DEX (децентрализованных бирж)
DEX_CONFIG = {
    "QUICKSWAP": {
        "NAME": "Quickswap",
        "ROUTER_ADDRESS": Web3.to_checksum_address("0xa5E0829CaCEd8fFDD4De3c43696c57F7D7A678ff"),
        "FACTORY_ADDRESS": Web3.to_checksum_address("0x5757371414417b8C6CAad45bAeF941aBc7d3Ab32")
    },
    "SUSHISWAP": {
        "NAME": "Sushiswap",
        "ROUTER_ADDRESS": Web3.to_checksum_address("0x1b02dA8Cb0d097eB8D57A175b88c7D8b47997506"),
        "FACTORY_ADDRESS": Web3.to_checksum_address("0xc35DADB65012eC5796536bD9864eD8773aBc74C4")
    }
}

# Параметры арбитража
ARB_PAIRS = [
    ("USDT", "USDC"),  # Стабильные пары с высокой ликвидностью
    ("USDT", "DAI"),
    ("LINK", "USDT"),  # Популярные альткойны
    ("UNI", "USDT"),
    ("AVAX", "USDT"),
    ("CRV", "USDT"),
    ("USDT", "WETH"),
    ("USDT", "WPOL"),
    ("USDT", "SUSHI"),
    ("USDT", "MANA")
]

MIN_PROFIT_PERCENT = -1  # Минимальная прибыль для сделки (1%)
MAX_REASONABLE_PROFIT = 10  # Максимальная реалистичная прибыль (фильтр аномалий)
MAX_TRADE_SIZE_USD = 1  # Максимальный размер сделки в USD
MIN_BALANCE = 0.1  # Минимальный баланс для работы
MAX_GAS_GWEI = 150  # Максимальная цена газа для работы
SLIPPAGE = 0.5  # Проскальзывание (%)
TEST_MODE = False # Режим тестирования (без реальных сделок)
DEBUG_MODE = True  # Режим отладки (подробные логи)

# Telegram настройки
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID')

# Настройки кошелька
PRIVATE_KEY = os.getenv('PRIVATE_KEY')
WALLET_ADDRESS = os.getenv('WALLET_ADDRESS')

# ======================================================================
# ОСНОВНЫЕ ФУНКЦИИ БОТА
# ======================================================================

class ArbitrageBot:
    def __init__(self):
        # Инициализация структуры здоровья RPC до любого подключения
        self.rpc_urls = list(RPC_URLS)
        self.rpc_health = {url: {"success": 0, "fail": 0, "latency_ms": 0.0} for url in self.rpc_urls}
        self.rpc_ban_until = {url: 0.0 for url in self.rpc_urls}  # временные исключения (timestamp)
        self.rpc_ban_cooldown_sec = float(os.getenv("RPC_EXCLUDE_COOLDOWN_SEC", "120"))

        self.w3 = self.init_web3()
        self.token_decimals = {}
        self.last_rpc_switch = 0
        self.rpc_switch_interval = 300  # 5 минут между переключениями RPC
        self.token_prices = {}  # Кэш цен токенов
        self._ttl_caches = {
            "pair": {},            # (dex, tokenA, tokenB) -> (address, exp)
            "amounts_out": {},     # (dex, path_tuple, amount_in_wei) -> (amounts, exp)
            "native_usd": {},      # ("MATIC_USD",) -> (price_usd, exp)
        }
        
        # Загрузка ABI из файлов
        self.erc20_abi = self.load_abi('erc20.abi')
        self.router_abi = self.load_abi('router.abi')
        self.factory_abi = self.load_abi('factory.abi')
        
        # Инициализация контрактов
        self.dex_contracts = {}
        for dex_id, config in DEX_CONFIG.items():
            self.dex_contracts[dex_id] = {
                "router": self.w3.eth.contract(
                    address=config["ROUTER_ADDRESS"],
                    abi=self.router_abi
                ),
                "factory": self.w3.eth.contract(
                    address=config["FACTORY_ADDRESS"],
                    abi=self.factory_abi
                )
            }

    def load_abi(self, filename):
        """Загружает ABI: локальный файл -> переменная окружения JSON -> URL -> встроенный запасной."""
        # 1) Локальный файл
        try:
            with open(filename) as f:
                abi = json.load(f)
                logging.info(f"ABI загружен из файла {filename}")
                return abi
        except Exception as e_file:
            logging.warning(f"Не удалось загрузить ABI из {filename}: {type(e_file).__name__}: {str(e_file)}")

        # 2) Переменная окружения с JSON
        env_key_json = filename.upper().replace('.', '_') + "_JSON"
        abi_json = os.getenv(env_key_json)
        if abi_json:
            try:
                abi = json.loads(abi_json)
                logging.info(f"ABI загружен из переменной окружения {env_key_json}")
                return abi
            except Exception as e_env_json:
                logging.warning(f"Некорректный JSON в {env_key_json}: {type(e_env_json).__name__}: {str(e_env_json)}")

        # 3) Переменная окружения с URL
        env_key_url = filename.upper().replace('.', '_') + "_URL"
        abi_url = os.getenv(env_key_url)
        if abi_url:
            try:
                resp = requests.get(abi_url, timeout=10)
                if resp.status_code == 200:
                    abi = resp.json()
                    logging.info(f"ABI загружен из URL {abi_url}")
                    return abi
                else:
                    logging.warning(f"Ошибка загрузки ABI с {abi_url}: {resp.status_code}")
            except Exception as e_url:
                logging.warning(f"Не удалось загрузить ABI с {abi_url}: {type(e_url).__name__}: {str(e_url)}")

        # 4) Встроенный запасной ABI
        key = filename.split('.')[0].lower()
        if key == 'erc20':
            logging.info("Используется встроенный запасной ERC20 ABI")
            return BACKUP_ERC20_ABI
        if key == 'router':
            logging.info("Используется встроенный запасной Router ABI")
            return BACKUP_ROUTER_ABI
        if key == 'factory':
            logging.info("Используется встроенный запасной Factory ABI")
            return BACKUP_FACTORY_ABI
        logging.error(f"Не удалось получить ABI для {filename}")
        return []

    def check_abi_loaded(self):
        """Проверяет успешность загрузки ABI файлов"""
        abi_status = []
        
        for name, abi in [
            ("ERC-20", self.erc20_abi),
            ("Router", self.router_abi),
            ("Factory", self.factory_abi)
        ]:
            status = "✅ Загружен" if abi else "❌ Ошибка загрузки"
            abi_status.append(f"{name}: {status}")
            
            if not abi:
                logging.error(f"Не удалось загрузить ABI для {name}")
        
        message = "Проверка ABI:\n" + "\n".join(abi_status)
        logging.info(message)
        self.send_telegram_message(message)
        
        # Остановка бота при ошибке загрузки
        if not self.erc20_abi or not self.router_abi or not self.factory_abi:
            error_msg = "Критическая ошибка: не загружены необходимые ABI! Бот остановлен."
            logging.error(error_msg)
            self.send_telegram_message(f"🚨 {error_msg}")
            sys.exit(1)

    def init_web3(self):
        """Инициализирует соединение с блокчейном с расширенной обработкой ошибок и резервами"""
        # сортируем кандидаты с учетом банов и исторического качества
        def score(url):
            h = self.rpc_health.get(url, {"success": 0, "fail": 0, "latency_ms": 999999})
            # штраф за бан
            banned = time.time() < self.rpc_ban_until.get(url, 0.0)
            ban_penalty = -1000 if banned else 0
            return (h.get("success", 0) - h.get("fail", 0)) - (h.get("latency_ms", 999999) / 1000.0) + ban_penalty

        candidates = sorted(self.rpc_urls, key=lambda u: score(u), reverse=True)

        last_error = None
        for url in candidates:
            if time.time() < self.rpc_ban_until.get(url, 0.0):
                continue
            try:
                start = time.time()
                w3 = Web3(Web3.HTTPProvider(url, request_kwargs={'timeout': 60}))
                # Проверка доступности простым вызовом
                block_num = self.rpc_call(lambda: w3.eth.block_number, on_error_log_prefix=f"Ошибка eth_blockNumber на {url}")
                latency_ms = (time.time() - start) * 1000
                self.rpc_health[url]["latency_ms"] = latency_ms
                self.rpc_health[url]["success"] += 1
                logging.info(f"Успешное подключение к Polygon через {url} (Блок #{block_num}, {latency_ms:.0f} мс)")
                return w3
            except Exception as e:
                last_error = e
                self.rpc_health[url]["fail"] += 1
                self.rpc_ban_until[url] = time.time() + self.rpc_ban_cooldown_sec
                logging.warning(f"Ошибка подключения к {url}: {type(e).__name__}: {str(e)}. Временный бан {int(self.rpc_ban_cooldown_sec)}с")

        raise ConnectionError(f"Не удалось подключиться ни к одному Polygon RPC. Последняя ошибка: {type(last_error).__name__ if last_error else 'Unknown'}")

    def switch_rpc(self):
        """Переключает на следующий доступный RPC"""
        current_time = time.time()
        if current_time - self.last_rpc_switch < self.rpc_switch_interval:
            return False
            
        self.last_rpc_switch = current_time
        
        current_url = self.w3.provider.endpoint_uri
        current_index = self.rpc_urls.index(current_url) if current_url in self.rpc_urls else -1
        next_index = (current_index + 1) % len(self.rpc_urls)
        
        # Отсортируем RPC по качеству (меньше латентность, больше успехов) и исключаем временно забаненные
        scored = []
        for i in range(len(self.rpc_urls)):
            url = self.rpc_urls[(next_index + i) % len(self.rpc_urls)]
            if time.time() < self.rpc_ban_until.get(url, 0.0):
                continue
            h = self.rpc_health.get(url, {"success": 0, "fail": 0, "latency_ms": 999999})
            score_val = (h["success"] - h["fail"]) - (h["latency_ms"] / 1000.0)
            scored.append((score_val, url))
        scored.sort(reverse=True)

        for _, url in scored:
            try:
                start = time.time()
                self.w3 = Web3(Web3.HTTPProvider(url, request_kwargs={'timeout': 60}))
                # Проверка доступности вызовом
                block = self.rpc_call(lambda: self.w3.eth.block_number, on_error_log_prefix=f"Ошибка eth_blockNumber на {url}")
                latency_ms = (time.time() - start) * 1000
                self.rpc_health[url]["latency_ms"] = latency_ms
                self.rpc_health[url]["success"] += 1
                logging.info(f"Переключились на RPC: {url} (Блок #{block}, {latency_ms:.0f} мс)")
                return True
            except Exception as e:
                self.rpc_health[url]["fail"] += 1
                self.rpc_ban_until[url] = time.time() + self.rpc_ban_cooldown_sec
                logging.warning(f"Ошибка при переключении на {url}: {type(e).__name__}: {str(e)}. Временный бан {int(self.rpc_ban_cooldown_sec)}с")
        
        logging.error("Не удалось переключиться ни на один RPC")
        return False

    def check_connection(self):
        """Проверяет подключение к блокчейну"""
        try:
            if self.w3.is_connected():
                return True
        except:
            pass
        
        logging.warning("Потеряно подключение к RPC, пробуем восстановить...")
        try:
            self.w3 = self.init_web3()
            return True
        except:
            return self.switch_rpc()

    # ======================== УТИЛИТЫ КЭША И RETRY ========================
    def _cache_get(self, cache_name, key):
        cache = self._ttl_caches.get(cache_name, {})
        value = cache.get(key)
        if not value:
            return None
        data, exp = value
        if time.time() > exp:
            # expired
            try:
                del cache[key]
            except Exception:
                pass
            return None
        return data

    def _cache_set(self, cache_name, key, data, ttl_seconds):
        cache = self._ttl_caches.setdefault(cache_name, {})
        cache[key] = (data, time.time() + ttl_seconds)

    def rpc_call(self, fn, *, retries=3, initial_backoff=0.25, backoff_factor=2.0, on_error_log_prefix=""):
        """Выполняет RPC-вызов с повторными попытками и экспоненциальной задержкой."""
        attempt = 0
        delay = initial_backoff
        while True:
            try:
                start = time.time()
                result = fn()
                # учесть метрику текущего провайдера
                try:
                    url = self.w3.provider.endpoint_uri
                    self.rpc_health[url]["success"] += 1
                    self.rpc_health[url]["latency_ms"] = (time.time() - start) * 1000
                except Exception:
                    pass
                return result
            except Exception as e:
                try:
                    url = self.w3.provider.endpoint_uri
                    self.rpc_health[url]["fail"] += 1
                except Exception:
                    pass
                attempt += 1
                if attempt > retries:
                    if on_error_log_prefix:
                        logging.error(f"{on_error_log_prefix}: {str(e)}")
                    raise
                time.sleep(delay)
                delay *= backoff_factor

    def send_telegram_message(self, message):
        """Отправляет сообщение в Telegram"""
        if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
            if DEBUG_MODE:
                logging.info("Telegram не настроен. Сообщение: " + message)
            return
        
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {
            'chat_id': TELEGRAM_CHAT_ID,
            'text': message,
            'parse_mode': 'HTML'
        }
        
        try:
            response = requests.post(url, json=payload, timeout=10)
            if response.status_code != 200:
                logging.error(f"Ошибка Telegram: {response.text}")
        except Exception as e:
            logging.error(f"Ошибка отправки в Telegram: {str(e)}")

    def get_token_decimals(self, token_symbol):
        """Возвращает количество знаков после запятой для токена"""
        if token_symbol not in TOKENS:
            logging.error(f"Токен {token_symbol} не найден в конфигурации")
            return 18  # Значение по умолчанию
        
        # Используем кэшированные значения
        if token_symbol in self.token_decimals:
            return self.token_decimals[token_symbol]
        
        token_address = TOKENS[token_symbol]
        contract = self.w3.eth.contract(address=token_address, abi=self.erc20_abi)
        
        try:
            decimals = self.rpc_call(lambda: contract.functions.decimals().call(), on_error_log_prefix=f"Ошибка получения decimals для {token_symbol}")
            self.token_decimals[token_symbol] = decimals
            return decimals
        except Exception:
            # Для стабильных монет возвращаем 6
            return 6 if token_symbol in ['USDT', 'USDC', 'DAI'] else 18

    def get_token_balance(self, token_symbol, address):
        """Возвращает баланс токена на кошельке"""
        if not self.check_connection():
            return 0
        
        if token_symbol not in TOKENS:
            logging.error(f"Токен {token_symbol} не найден в конфигурации")
            return 0
        
        token_address = TOKENS[token_symbol]
        contract = self.w3.eth.contract(address=token_address, abi=self.erc20_abi)
        
        try:
            balance = contract.functions.balanceOf(address).call()
            decimals = self.get_token_decimals(token_symbol)
            return balance / (10 ** decimals)
        except Exception as e:
            logging.error(f"Ошибка получения баланса {token_symbol}: {str(e)}")
            return 0

    def get_gas_price(self):
        """Возвращает текущую цену газа в gwei"""
        if not self.check_connection():
            return MAX_GAS_GWEI + 1  # Для предотвращения торгов
        
        try:
            return self.w3.eth.gas_price / (10**9)
        except:
            return 50  # Значение по умолчанию

    def get_token_price(self, token_symbol):
        """Получает приблизительную цену токена в USD (упрощенная версия)"""
        if token_symbol in self.token_prices:
            return self.token_prices[token_symbol]
        
        # Для стабильных монет
        if token_symbol in ["USDT", "USDC", "DAI"]:
            price = 1.0
        # Для ETH
        elif token_symbol == "WETH":
            price = 3500  # Примерное значение
        # Для других токенов
        else:
            # В реальном боте здесь должен быть вызов API цен
            price = 1.0 if token_symbol == "USDT" else 0.5
        
        self.token_prices[token_symbol] = price
        return price

    def check_pool_exists(self, dex_id, tokenA, tokenB):
        """Проверяет существование пула ликвидности с кэшем адреса пары"""
        if not self.check_connection():
            return False
        
        tokenA_addr = TOKENS[tokenA]
        tokenB_addr = TOKENS[tokenB]
        factory = self.dex_contracts[dex_id]["factory"]

        key = (dex_id, tokenA_addr, tokenB_addr)
        cached = self._cache_get("pair", key)
        if cached is not None:
            return cached != '0x0000000000000000000000000000000000000000'

        try:
            pair_address = self.rpc_call(
                lambda: factory.functions.getPair(tokenA_addr, tokenB_addr).call(),
                on_error_log_prefix=f"Ошибка проверки пула {tokenA}/{tokenB} на {dex_id}"
            )
            # Кэшируем на 1 час
            self._cache_set("pair", key, pair_address, ttl_seconds=3600)
            return pair_address != '0x0000000000000000000000000000000000000000'
        except Exception:
            return False

    def _get_amounts_out_cached(self, dex_id, amount_in_wei, path):
        """Возвращает amountsOut с кэшем на 2 секунды."""
        router = self.dex_contracts[dex_id]["router"]
        path_tuple = tuple(path)
        key = (dex_id, path_tuple, int(amount_in_wei))
        cached = self._cache_get("amounts_out", key)
        if cached is not None:
            return cached
        try:
            amounts_out = self.rpc_call(
                lambda: router.functions.getAmountsOut(amount_in_wei, list(path_tuple)).call(),
                on_error_log_prefix=f"Ошибка getAmountsOut на {dex_id}"
            )
            self._cache_set("amounts_out", key, amounts_out, ttl_seconds=2)
            return amounts_out
        except Exception:
            return []

    def get_dex_price(self, dex_id, token_in, token_out, amount_in):
        """Получает цену обмена на конкретной DEX (с кэшем и маршрутизацией через WETH при необходимости)"""
        if not self.check_connection():
            return 0
        
        token_in_addr = TOKENS[token_in]
        token_out_addr = TOKENS[token_out]
        decimals_in = self.get_token_decimals(token_in)
        amount_in_wei = int(amount_in * (10 ** decimals_in))

        # Определяем маршрут: прямой или через WETH
        if self.check_pool_exists(dex_id, token_in, token_out):
            path = [token_in_addr, token_out_addr]
        else:
            if token_in == "WETH" or token_out == "WETH":
                return 0
            weth_addr = TOKENS["WETH"]
            path = [token_in_addr, weth_addr, token_out_addr]

        try:
            amounts_out = self._get_amounts_out_cached(dex_id, amount_in_wei, path)
            if amounts_out and len(amounts_out) >= 2:
                decimals_out = self.get_token_decimals(token_out)
                return amounts_out[-1] / (10 ** decimals_out)
            return 0
        except exceptions.ContractLogicError as e:
            error_str = str(e)
            if "INSUFFICIENT_LIQUIDITY" in error_str:
                logging.info(f"Мало ликвидности для {token_in}/{token_out} на {dex_id}")
            else:
                logging.error(f"Ошибка контракта на {dex_id}: {error_str}")
            return 0
        except Exception as e:
            logging.error(f"Общая ошибка при получении цены на {dex_id}: {str(e)}")
            return 0

    def get_dex_price_via_weth(self, dex_id, token_in, token_out, amount_in):
        """Получает цену через WETH (с кэшем). Оставлено для совместимости, использует общую логику."""
        if not self.check_connection():
            return 0

        token_in_addr = TOKENS[token_in]
        weth_addr = TOKENS["WETH"]
        token_out_addr = TOKENS[token_out]
        decimals_in = self.get_token_decimals(token_in)
        amount_in_wei = int(amount_in * (10 ** decimals_in))
        path = [token_in_addr, weth_addr, token_out_addr]

        try:
            amounts_out = self._get_amounts_out_cached(dex_id, amount_in_wei, path)
            if amounts_out and len(amounts_out) >= 3:
                decimals_out = self.get_token_decimals(token_out)
                return amounts_out[-1] / (10 ** decimals_out)
            return 0
        except Exception as e:
            logging.error(f"Ошибка получения цены через WETH: {str(e)}")
            return 0

    # ======================== ОЦЕНКА ГАЗА И СИМУЛЯЦИЯ ========================
    def get_native_token_price_usd(self):
        """Получает цену MATIC в USD с кэшем на 60 секунд."""
        cached = self._cache_get("native_usd", ("MATIC_USD",))
        if cached is not None:
            return cached
        try:
            resp = requests.get(
                "https://api.coingecko.com/api/v3/simple/price",
                params={"ids": "polygon-pos", "vs_currencies": "usd"},
                timeout=5
            )
            if resp.status_code == 200:
                price = float(resp.json().get("polygon-pos", {}).get("usd", 0.7))
                self._cache_set("native_usd", ("MATIC_USD",), price, ttl_seconds=60)
                return price
        except Exception:
            pass
        # Фолбэк значение
        price = 0.7
        self._cache_set("native_usd", ("MATIC_USD",), price, ttl_seconds=60)
        return price

    def estimate_gas_cost(self):
        """Оценивает стоимость газа для цикла (approve + 2 свопа) в USD."""
        try:
            gwei = self.get_gas_price()
        except Exception:
            gwei = 50
        # Приблизительные лимиты газа
        APPROVE_GAS = 70000
        SWAP_GAS = 180000
        total_gas = APPROVE_GAS + 2 * SWAP_GAS
        matic_price_usd = self.get_native_token_price_usd()
        # 1 gwei = 1e-9 ETH/MATIC; стоимость = gas * gwei * 1e-9 * matic_usd
        cost_usd = total_gas * gwei * 1e-9 * matic_price_usd
        return cost_usd

    def simulate_arbitrage_cycle(self, base_token, quote_token, buy_dex, sell_dex, amount_in_quote):
        """Симулирует цикл: купить base за quote на buy_dex, продать base за quote на sell_dex.
        Возвращает словарь с деталями и прибылями (в quote).
        """
        # Шаг 1: quote -> base на buy_dex
        base_bought = self.get_dex_price(buy_dex, quote_token, base_token, amount_in_quote)
        if base_bought <= 0:
            return None
        # Шаг 2: base -> quote на sell_dex
        quote_received = self.get_dex_price(sell_dex, base_token, quote_token, base_bought)
        if quote_received <= 0:
            return None

        gross_profit_quote = quote_received - amount_in_quote
        gross_profit_percent = (gross_profit_quote / amount_in_quote) * 100
        gas_cost_usd = self.estimate_gas_cost()
        quote_price_usd = self.get_token_price(quote_token)
        gas_cost_in_quote = gas_cost_usd / max(quote_price_usd, 1e-9)
        net_profit_quote = gross_profit_quote - gas_cost_in_quote
        net_profit_percent = (net_profit_quote / amount_in_quote) * 100

        return {
            "base_token": base_token,
            "quote_token": quote_token,
            "buy_dex": buy_dex,
            "sell_dex": sell_dex,
            "amount_in_quote": amount_in_quote,
            "base_bought": base_bought,
            "quote_received": quote_received,
            "gross_profit_quote": gross_profit_quote,
            "gross_profit_percent": gross_profit_percent,
            "gas_cost_usd": gas_cost_usd,
            "net_profit_quote": net_profit_quote,
            "net_profit_percent": net_profit_percent,
        }

    def find_arbitrage_opportunities(self):
        """Ищет арбитражные возможности: сравнение цен одного и того же актива на разных DEX.
        Для пары (quote/base) ищем: купить base за quote на DEX_A и продать base за quote на DEX_B.
        Возвращает список возможностей с учетом газа.
        """
        if not self.check_connection():
            return []
        
        opportunities = []

        # Определяем параллельный пул
        dex_ids = list(DEX_CONFIG.keys())

        def choose_sample_amount_usd(token_quote, token_base):
            # Простая эвристика: stable/stable -> 1000 USD, иначе 50 USD
            stables = {"USDT", "USDC", "DAI"}
            if token_quote in stables and token_base in stables:
                return 1000.0
            return 50.0

        for quote_token, base_token in ARB_PAIRS:
            if DEBUG_MODE:
                logging.info(f"Проверка пары (quote/base): {quote_token}/{base_token}")

            # Подготовим входную сумму в quote токене
            sample_usd = choose_sample_amount_usd(quote_token, base_token)
            quote_price_usd = self.get_token_price(quote_token)
            amount_in_quote = sample_usd / max(quote_price_usd, 1e-9)

            # Предвалидация: есть ли хотя бы один прямой или через WETH маршрут для покупки и продажи
            available_buy = []
            for dex in dex_ids:
                if self.check_pool_exists(dex, quote_token, base_token) or (
                    quote_token != "WETH" and base_token != "WETH" and self.check_pool_exists(dex, quote_token, "WETH") and self.check_pool_exists(dex, "WETH", base_token)
                ):
                    available_buy.append(dex)
            if len(available_buy) < 1:
                if DEBUG_MODE:
                    logging.info("  Нет валидных маршрутов для покупки")
                continue

            # Сначала в параллели получим, сколько base мы купим на каждом DEX за amount_in_quote
            base_bought_per_dex = {}
            with ThreadPoolExecutor(max_workers=len(dex_ids)) as executor:
                futures = {
                    executor.submit(self.get_dex_price, dex, quote_token, base_token, amount_in_quote): dex
                    for dex in dex_ids
                }
                for fut in as_completed(futures):
                    dex = futures[fut]
                    try:
                        base_bought = fut.result()
                        base_bought_per_dex[dex] = base_bought
                    except Exception as e:
                        base_bought_per_dex[dex] = 0

            # Для каждого buy_dex, параллельно оценим продажу на всех sell_dex
            for buy_dex, base_bought in base_bought_per_dex.items():
                if base_bought <= 0:
                    continue
                with ThreadPoolExecutor(max_workers=len(dex_ids)) as executor:
                    futures = {
                        executor.submit(self.get_dex_price, dex, base_token, quote_token, base_bought): dex
                        for dex in dex_ids if dex != buy_dex
                    }
                    for fut in as_completed(futures):
                        sell_dex = futures[fut]
                        try:
                            quote_received = fut.result()
                        except Exception:
                            quote_received = 0
                        if quote_received <= 0:
                            continue

                        gross_profit_quote = quote_received - amount_in_quote
                        gross_profit_percent = (gross_profit_quote / amount_in_quote) * 100
                        gas_cost_usd = self.estimate_gas_cost()
                        gas_cost_in_quote = gas_cost_usd / max(quote_price_usd, 1e-9)
                        net_profit_quote = gross_profit_quote - gas_cost_in_quote
                        net_profit_percent = (net_profit_quote / amount_in_quote) * 100

                        if DEBUG_MODE:
                            logging.info(
                                f"  {quote_token}/{base_token} | buy {buy_dex} -> sell {sell_dex} | in: {amount_in_quote:.6f} {quote_token} | "
                                f"base: {base_bought:.6f} {base_token} | out: {quote_received:.6f} {quote_token} | "
                                f"gross%: {gross_profit_percent:.4f} | gas$: {gas_cost_usd:.4f} | net%: {net_profit_percent:.4f}"
                            )

                        # Отсеиваем аномалии и неприбыльные
                        if abs(gross_profit_percent) > MAX_REASONABLE_PROFIT:
                            continue
                        if net_profit_percent < max(MIN_PROFIT_PERCENT, 0):
                            continue

                        opportunity = {
                            "pair": (quote_token, base_token),
                            "quote_token": quote_token,
                            "base_token": base_token,
                            "buy_dex": buy_dex,
                            "sell_dex": sell_dex,
                            "amount_in": amount_in_quote,  # совместимость
                            "amount_in_quote": amount_in_quote,
                            "expected_base_bought": base_bought,
                            "expected_quote_out": quote_received,
                            "profit_percent": net_profit_percent,  # совместимость
                            "net_profit_percent": net_profit_percent,
                            "gross_profit_percent": gross_profit_percent,
                            "gas_cost_usd": gas_cost_usd,
                        }
                        opportunities.append(opportunity)

        # Сортируем по убыванию чистой прибыли
        return sorted(opportunities, key=lambda x: x.get("net_profit_percent", x.get("profit_percent", 0)), reverse=True)

    def check_allowance(self, token_symbol, dex_id):
        """Проверяет разрешение на расход токена"""
        if not self.check_connection():
            return 0
        
        token_address = TOKENS[token_symbol]
        router_address = DEX_CONFIG[dex_id]["ROUTER_ADDRESS"]
        token_contract = self.w3.eth.contract(address=token_address, abi=self.erc20_abi)
        
        try:
            return token_contract.functions.allowance(WALLET_ADDRESS, router_address).call()
        except Exception as e:
            logging.error(f"Ошибка получения разрешения: {str(e)}")
            return 0

    def approve_token(self, token_symbol, dex_id, amount_in):
        """Утверждает расход токенов для DEX"""
        if not self.check_connection():
            return False
        
        token_address = TOKENS[token_symbol]
        router_address = DEX_CONFIG[dex_id]["ROUTER_ADDRESS"]
        decimals = self.get_token_decimals(token_symbol)
        amount_in_wei = int(amount_in * (10 ** decimals))
        
        # Проверяем текущее разрешение
        current_allowance = self.check_allowance(token_symbol, dex_id)
        if current_allowance >= amount_in_wei:
            return True
        
        token_contract = self.w3.eth.contract(address=token_address, abi=self.erc20_abi)
        
        try:
            # Рассчитываем комиссию газа
            gas_price = self.w3.eth.gas_price
            gas_estimate = 70000  # Стандартный газ для approve
            
            # Строим транзакцию
            tx = token_contract.functions.approve(
                router_address,
                2**256 - 1  # Максимальное значение
            ).build_transaction({
                'from': WALLET_ADDRESS,
                'nonce': self.w3.eth.get_transaction_count(WALLET_ADDRESS),
                'gasPrice': gas_price,
                'gas': gas_estimate
            })
            
            if TEST_MODE:
                logging.info(f"[ТЕСТ] Утверждение {token_symbol} на {dex_id}")
                return True
            
            # Подписываем и отправляем транзакцию
            signed_tx = self.w3.eth.account.sign_transaction(tx, PRIVATE_KEY)
            tx_hash = self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
            
            # Ждем подтверждения
            tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=300)
            
            if tx_receipt.status == 1:
                logging.info(f"Утверждение успешно: {tx_hash.hex()}")
                return True
            else:
                logging.error("Ошибка утверждения")
                return False
                
        except Exception as e:
            error_msg = f"Ошибка утверждения: {str(e)}"
            logging.error(error_msg)
            self.send_telegram_message(f"⚠️ {error_msg}")
            return False

    def execute_swap(self, dex_id, token_in, token_out, amount_in):
        """Выполняет обмен токенов на указанной DEX"""
        if not self.check_connection():
            return None, 0
        
        router = self.dex_contracts[dex_id]["router"]
        token_in_addr = TOKENS[token_in]
        token_out_addr = TOKENS[token_out]
        decimals_in = self.get_token_decimals(token_in)
        amount_in_wei = int(amount_in * (10 ** decimals_in))
        
        # Определяем путь обмена
        if self.check_pool_exists(dex_id, token_in, token_out):
            path = [token_in_addr, token_out_addr]
        else:
            weth_addr = TOKENS["WETH"]
            path = [token_in_addr, weth_addr, token_out_addr]
            logging.info(f"Используем маршрут через WETH")
        
        try:
            # Получаем ожидаемый результат
            amounts_out = router.functions.getAmountsOut(amount_in_wei, path).call()
            if not amounts_out or len(amounts_out) < 2:
                logging.error("Не удалось получить amounts_out")
                return None, 0
            
            # Рассчитываем минимальное количество с учетом проскальзывания
            amount_out_min = int(amounts_out[-1] * (100 - SLIPPAGE) / 100)
            
            # Для тестового режима
            if TEST_MODE:
                decimals_out = self.get_token_decimals(token_out)
                amount_out = amounts_out[-1] / (10 ** decimals_out)
                logging.info(f"[ТЕСТ] Своп {amount_in} {token_in} -> {amount_out:.6f} {token_out}")
                return "test_tx_hash", amount_out
            
            # Утверждаем расход токенов
            if not self.approve_token(token_in, dex_id, amount_in):
                return None, 0
            
            # Строим транзакцию
            tx = router.functions.swapExactTokensForTokens(
                amount_in_wei,
                amount_out_min,
                path,
                WALLET_ADDRESS,
                int(time.time()) + 1200  # 20 минут
            ).build_transaction({
                'from': WALLET_ADDRESS,
                'nonce': self.w3.eth.get_transaction_count(WALLET_ADDRESS),
                'gasPrice': self.w3.eth.gas_price,
                'gas': 350000  # Лимит газа
            })
            
            # Подписываем транзакцию
            signed_tx = self.w3.eth.account.sign_transaction(tx, PRIVATE_KEY)
            
            # Отправляем транзакцию
            tx_hash = self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
            logging.info(f"Транзакция отправлена: {tx_hash.hex()}")
            
            # Ждем подтверждения
            tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=600)
            
            if tx_receipt.status == 1:
                # Получаем фактическое количество
                decimals_out = self.get_token_decimals(token_out)
                amount_out = amounts_out[-1] / (10 ** decimals_out)
                return tx_hash.hex(), amount_out
            else:
                logging.error("Транзакция не удалась")
                return None, 0
                
        except Exception as e:
            error_msg = f"Ошибка обмена: {str(e)}"
            logging.error(error_msg)
            self.send_telegram_message(f"⚠️ {error_msg}")
            return None, 0

    def execute_arbitrage(self, opportunity):
        """Выполняет арбитражную сделку с корректной последовательностью (quote -> base -> quote)."""
        quote_token = opportunity.get("quote_token", opportunity["pair"][0])
        base_token = opportunity.get("base_token", opportunity["pair"][1])
        buy_dex = opportunity["buy_dex"]
        sell_dex = opportunity["sell_dex"]

        # Рассчитываем доступную сумму для торговли в quote токене
        balance = self.get_token_balance(quote_token, WALLET_ADDRESS)
        token_price = self.get_token_price(quote_token)
        max_trade = MAX_TRADE_SIZE_USD / max(token_price, 1e-9)

        amount_in_quote = min(balance, max_trade, opportunity.get("amount_in_quote", opportunity.get("amount_in", 0)))

        if amount_in_quote < MIN_BALANCE:
            error_msg = f"Недостаточный баланс {quote_token}: {balance:.6f} < {MIN_BALANCE}"
            logging.error(error_msg)
            return False

        logging.info(f"Начало арбитража: {amount_in_quote:.6f} {quote_token}")

        # Шаг 1: Покупаем base за quote на buy_dex
        tx_buy, base_bought = self.execute_swap(
            dex_id=buy_dex,
            token_in=quote_token,
            token_out=base_token,
            amount_in=amount_in_quote
        )

        if not tx_buy or base_bought <= 0:
            logging.error("Ошибка покупки, отмена арбитража")
            return False

        time.sleep(3)  # Пауза между сделками

        # Шаг 2: Продаем base за quote на sell_dex
        tx_sell, quote_received = self.execute_swap(
            dex_id=sell_dex,
            token_in=base_token,
            token_out=quote_token,
            amount_in=base_bought
        )

        if not tx_sell or quote_received <= 0:
            logging.error("Ошибка продажи")
            return False

        # Рассчитываем прибыль в quote
        gross_profit_quote = quote_received - amount_in_quote
        gas_cost_usd = self.estimate_gas_cost()
        gas_cost_in_quote = gas_cost_usd / max(token_price, 1e-9)
        net_profit_quote = gross_profit_quote - gas_cost_in_quote
        net_profit_percent = (net_profit_quote / amount_in_quote) * 100

        # Отчет о сделке
        report = (
            f"✅ Арбитраж завершен\n"
            f"Пара (quote/base): {quote_token}/{base_token}\n"
            f"Чистая прибыль: {net_profit_quote:.6f} {quote_token} ({net_profit_percent:.4f}%)\n"
            f"Покупка: {amount_in_quote:.6f} {quote_token} -> {base_bought:.6f} {base_token} на {buy_dex}\n"
            f"Продажа: {base_bought:.6f} {base_token} -> {quote_received:.6f} {quote_token} на {sell_dex}\n"
            f"Оценка газа: ${gas_cost_usd:.4f}"
        )

        logging.info(report)
        self.send_telegram_message(report)
        return True

    def run(self):
        """Основной цикл работы бота"""
        # Проверка настроек
        if not PRIVATE_KEY or not WALLET_ADDRESS:
            error_msg = "PRIVATE_KEY или WALLET_ADDRESS не установлены!"
            logging.error(error_msg)
            self.send_telegram_message(f"⚠️ {error_msg}")
            return
        
        # Стартовое сообщение
        start_msg = (
            f"🚀 Арбитражный бот запущен\n"
            f"Режим: {'ТЕСТ' if TEST_MODE else 'РЕАЛЬНЫЙ'}\n"
            f"Кошелек: {WALLET_ADDRESS[:6]}...{WALLET_ADDRESS[-4:]}\n"
            f"RPC: {self.w3.provider.endpoint_uri}\n"
            f"Мин. прибыль: {MIN_PROFIT_PERCENT}%"
        )
        
        logging.info(start_msg)
        self.send_telegram_message(start_msg)
        
        cycle_count = 0
        last_success = time.time()
        
        while True:
            try:
                cycle_count += 1
                current_time = datetime.now().strftime('%H:%M:%S')
                logging.info(f"\nЦикл #{cycle_count} - {current_time}")
                
                # Проверка подключения
                if not self.check_connection():
                    time.sleep(10)
                    continue
                
                # Проверка газа
                gas_price = self.get_gas_price()
                if gas_price > MAX_GAS_GWEI:
                    msg = f"Высокий газ: {gas_price:.2f} gwei > {MAX_GAS_GWEI} gwei. Ждем..."
                    logging.warning(msg)
                    time.sleep(60)
                    continue
                
                # Поиск возможностей
                opportunities = self.find_arbitrage_opportunities()
                
                if opportunities:
                    best = opportunities[0]
                    logging.info(f"Лучшая возможность: {best['profit_percent']:.4f}% для {best['pair'][0]}/{best['pair'][1]}")
                    
                    if TEST_MODE:
                        logging.info("Тестовый режим: сделка не выполняется")
                    else:
                        if self.execute_arbitrage(best):
                            last_success = time.time()
                else:
                    logging.info("Арбитражных возможностей не найдено")
                
                # Пауза между циклами
                sleep_time = 20
                logging.info(f"Ожидание {sleep_time} сек...")
                time.sleep(sleep_time)
                
            except KeyboardInterrupt:
                logging.info("Бот остановлен пользователем")
                self.send_telegram_message("⏹ Бот остановлен")
                break
            except Exception as e:
                error_msg = f"Ошибка: {str(e)}"
                logging.exception(error_msg)
                self.send_telegram_message(f"⚠️ {error_msg}")
                time.sleep(30)

# Запуск бота
if __name__ == "__main__":
    bot = ArbitrageBot()
    bot.run()