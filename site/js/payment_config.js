/**
 * payment_config.js — централизованный конфиг платежных ссылок Pixie Pro.
 *
 * Все ссылки на платёжные провайдеры задаются здесь и динамически
 * подставляются в DOM при загрузке страницы. Это позволяет:
 * 1. Менять ссылки в одном месте
 * 2. Скрипты и URL платежей не зашиты в код
 */
const PIXIE_PAYMENT_CONFIG = {
    lava_monthly: "https://app.lava.top/products/cb23c364-dfb4-43b1-ae98-5805216c63d0",
    lava_yearly: "https://app.lava.top/products/3e35ab00-cacd-4418-8dcb-bcf71dbf96c0",
    successUrl: "https://pixie-ai.pro/success.html"
};

/**
 * Подставляет ссылки оплаты в элементы с data-payment-keys.
 * Пример: <a data-payment-key="lava_monthly" href="#">Buy Monthly</a>
 */
function applyPaymentLinks() {
  document.querySelectorAll("[data-payment-key]").forEach((el) => {
    const key = el.getAttribute("data-payment-key");
    let url = null;

    if (key === "lava_monthly") url = PIXIE_PAYMENT_CONFIG.lava_monthly;
    else if (key === "lava_yearly") url = PIXIE_PAYMENT_CONFIG.lava_yearly;

    if (url) {
      el.setAttribute("href", url);
    }
  });
}

// Запускаем после загрузки DOM
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", applyPaymentLinks);
} else {
  applyPaymentLinks();
}