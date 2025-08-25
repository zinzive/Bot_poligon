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

# Обновленный список RPC-серверов
RPC_URLS = [
    "https://polygon.llamarpc.com",
    "https://polygon.rpc.blxrbdn.com",
    "https://polygon-mainnet.public.blastapi.io",
    "https://polygon.blockpi.network/v1/rpc/public"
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
        self.w3 = self.init_web3()
        self.token_decimals = {}
        self.last_rpc_switch = 0
        self.rpc_switch_interval = 300  # 5 минут между переключениями RPC
        self.token_prices = {}  # Кэш цен токенов
        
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
        """Загружает ABI из файла"""
        try:
            with open(filename) as f:
                return json.load(f)
        except Exception as e:
            logging.error(f"Ошибка загрузки {filename}: {str(e)}")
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
        """Инициализирует соединение с блокчейном"""
        for url in RPC_URLS:
            try:
                w3 = Web3(Web3.HTTPProvider(url, request_kwargs={'timeout': 60}))
                if w3.is_connected():
                    block = w3.eth.block_number
                    logging.info(f"Успешное подключение к Polygon через {url} (Блок #{block})")
                    return w3
                else:
                    logging.warning(f"Не удалось подключиться к {url}")
            except Exception as e:
                logging.warning(f"Ошибка подключения к {url}: {str(e)}")
        
        raise ConnectionError("Не удалось подключиться ни к одному Polygon RPC")

    def switch_rpc(self):
        """Переключает на следующий доступный RPC"""
        current_time = time.time()
        if current_time - self.last_rpc_switch < self.rpc_switch_interval:
            return False
            
        self.last_rpc_switch = current_time
        
        current_url = self.w3.provider.endpoint_uri
        current_index = RPC_URLS.index(current_url) if current_url in RPC_URLS else -1
        next_index = (current_index + 1) % len(RPC_URLS)
        
        for i in range(len(RPC_URLS)):
            url = RPC_URLS[(next_index + i) % len(RPC_URLS)]
            try:
                self.w3 = Web3(Web3.HTTPProvider(url, request_kwargs={'timeout': 60}))
                if self.w3.is_connected():
                    block = self.w3.eth.block_number
                    logging.info(f"Переключились на RPC: {url} (Блок #{block})")
                    return True
            except Exception as e:
                logging.warning(f"Ошибка при переключении на {url}: {str(e)}")
        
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
            decimals = contract.functions.decimals().call()
            self.token_decimals[token_symbol] = decimals
            return decimals
        except Exception as e:
            logging.error(f"Ошибка получения decimals для {token_symbol}: {str(e)}")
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
        """Проверяет существование пула ликвидности"""
        if not self.check_connection():
            return False
        
        tokenA_addr = TOKENS[tokenA]
        tokenB_addr = TOKENS[tokenB]
        factory = self.dex_contracts[dex_id]["factory"]
        
        try:
            pair_address = factory.functions.getPair(tokenA_addr, tokenB_addr).call()
            return pair_address != '0x0000000000000000000000000000000000000000'
        except Exception as e:
            logging.error(f"Ошибка проверки пула {tokenA}/{tokenB} на {dex_id}: {str(e)}")
            return False

    def get_dex_price(self, dex_id, token_in, token_out, amount_in):
        """Получает цену обмена на конкретной DEX"""
        if not self.check_connection():
            return 0
        
        # Проверяем существование прямого пула
        direct_pool_exists = self.check_pool_exists(dex_id, token_in, token_out)
        
        # Если прямого пула нет, используем WETH как промежуточный токен
        if not direct_pool_exists:
            if token_in == "WETH" or token_out == "WETH":
                return 0
            return self.get_dex_price_via_weth(dex_id, token_in, token_out, amount_in)
        
        router = self.dex_contracts[dex_id]["router"]
        token_in_addr = TOKENS[token_in]
        token_out_addr = TOKENS[token_out]
        decimals_in = self.get_token_decimals(token_in)
        amount_in_wei = int(amount_in * (10 ** decimals_in))
        
        path = [token_in_addr, token_out_addr]
        
        try:
            amounts_out = router.functions.getAmountsOut(amount_in_wei, path).call()
            if amounts_out and len(amounts_out) >= 2:
                decimals_out = self.get_token_decimals(token_out)
                return amounts_out[1] / (10 ** decimals_out)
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
        """Получает цену через промежуточный токен WETH"""
        if not self.check_connection():
            return 0
        
        router = self.dex_contracts[dex_id]["router"]
        token_in_addr = TOKENS[token_in]
        weth_addr = TOKENS["WETH"]
        token_out_addr = TOKENS[token_out]
        decimals_in = self.get_token_decimals(token_in)
        amount_in_wei = int(amount_in * (10 ** decimals_in))
        path = [token_in_addr, weth_addr, token_out_addr]
        
        try:
            amounts_out = router.functions.getAmountsOut(amount_in_wei, path).call()
            if amounts_out and len(amounts_out) >= 3:
                decimals_out = self.get_token_decimals(token_out)
                return amounts_out[2] / (10 ** decimals_out)
            return 0
        except Exception as e:
            logging.error(f"Ошибка получения цены через WETH: {str(e)}")
            return 0

    def find_arbitrage_opportunities(self):
        """Ищет арбитражные возможности по всем парам и DEX"""
        if not self.check_connection():
            return []
        
        opportunities = []
        base_amount = 100  # Базовая сумма для расчета
        
        for tokenA, tokenB in ARB_PAIRS:
            if DEBUG_MODE:
                logging.info(f"Проверка пары: {tokenA}/{tokenB}")
            
            # Получаем все комбинации DEX
            dex_ids = list(DEX_CONFIG.keys())
            
            for buy_dex in dex_ids:
                for sell_dex in dex_ids:
                    if buy_dex == sell_dex:
                        continue
                    
                    if DEBUG_MODE:
                        logging.info(f"  Комбинация: купить на {buy_dex}, продать на {sell_dex}")
                    
                    # Получаем цену покупки
                    buy_price = self.get_dex_price(buy_dex, tokenA, tokenB, base_amount)
                    if buy_price <= 0:
                        if DEBUG_MODE:
                            logging.info(f"    Не удалось получить цену покупки")
                        continue
                    
                    # Получаем цену продажи
                    sell_price = self.get_dex_price(sell_dex, tokenB, tokenA, buy_price)
                    if sell_price <= 0:
                        if DEBUG_MODE:
                            logging.info(f"    Не удалось получить цену продажи")
                        continue
                    
                    # Рассчитываем прибыль
                    profit = sell_price - base_amount
                    profit_percent = (profit / base_amount) * 100
                    
                    if DEBUG_MODE:
                        logging.info(f"    Результат: прибыль {profit_percent:.4f}%")
                    
                    # Фильтрация нереалистичной прибыли
                    if abs(profit_percent) > MAX_REASONABLE_PROFIT:
                        if DEBUG_MODE:
                            logging.info(f"    Нереалистичная прибыль, пропускаем")
                        continue
                    
                    # Проверяем минимальную прибыль
                    if profit_percent >= MIN_PROFIT_PERCENT:
                        opportunity = {
                            "pair": (tokenA, tokenB),
                            "buy_dex": buy_dex,
                            "sell_dex": sell_dex,
                            "profit_percent": profit_percent,
                            "buy_price": buy_price,
                            "sell_price": sell_price,
                            "amount_in": base_amount
                        }
                        opportunities.append(opportunity)
                        logging.info(f"Найдена возможность: {profit_percent:.4f}% для {tokenA}/{tokenB}")
        
        # Сортируем по убыванию прибыли
        return sorted(opportunities, key=lambda x: x["profit_percent"], reverse=True)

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
        """Выполняет арбитражную сделку"""
        tokenA, tokenB = opportunity["pair"]
        buy_dex = opportunity["buy_dex"]
        sell_dex = opportunity["sell_dex"]
        
        # Рассчитываем доступную сумму для торговли
        balance = self.get_token_balance(tokenA, WALLET_ADDRESS)
        token_price = self.get_token_price(tokenA)
        max_trade = MAX_TRADE_SIZE_USD / token_price
        
        amount_in = min(balance, max_trade, opportunity["amount_in"])
        
        if amount_in < MIN_BALANCE:
            error_msg = f"Недостаточный баланс {tokenA}: {balance:.6f} < {MIN_BALANCE}"
            logging.error(error_msg)
            return False
        
        logging.info(f"Начало арбитража: {amount_in:.6f} {tokenA}")
        
        # Шаг 1: Покупаем tokenB
        tx_buy, amount_bought = self.execute_swap(
            dex_id=buy_dex,
            token_in=tokenA,
            token_out=tokenB,
            amount_in=amount_in
        )
        
        if not tx_buy or amount_bought <= 0:
            logging.error("Ошибка покупки, отмена арбитража")
            return False
        
        time.sleep(3)  # Пауза между сделками
        
        # Шаг 2: Продаем tokenB
        tx_sell, amount_sold = self.execute_swap(
            dex_id=sell_dex,
            token_in=tokenB,
            token_out=tokenA,
            amount_in=amount_bought
        )
        
        if not tx_sell or amount_sold <= 0:
            logging.error("Ошибка продажи")
            return False
        
        # Рассчитываем прибыль
        profit = amount_sold - amount_in
        profit_percent = (profit / amount_in) * 100
        
        # Отчет о сделке
        report = (
            f"✅ Арбитраж завершен\n"
            f"Пара: {tokenA}/{tokenB}\n"
            f"Прибыль: {profit:.6f} {tokenA} ({profit_percent:.4f}%)\n"
            f"Покупка: {amount_in:.6f} {tokenA} -> {amount_bought:.6f} {tokenB} на {buy_dex}\n"
            f"Продажа: {amount_bought:.6f} {tokenB} -> {amount_sold:.6f} {tokenA} на {sell_dex}"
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