/**
 * payment_config.js — central config of the Pixie Pro payment links.
 *
 * All payment provider links are set here and inserted into the DOM
 * when the page loads. This lets us:
 * 1. Change the links in one place
 * 2. Keep payment scripts and URLs out of the markup
 */
const PIXIE_PAYMENT_CONFIG = {
    lava_monthly: "https://app.lava.top/products/cb23c364-dfb4-43b1-ae98-5805216c63d0",
    lava_yearly: "https://app.lava.top/products/3e35ab00-cacd-4418-8dcb-bcf71dbf96c0",
    successUrl: "https://pixie-ai.pro/success.html"
};

/**
 * Inserts payment links into elements with data-payment-keys.
 * Example: <a data-payment-key="lava_monthly" href="#">Buy Monthly</a>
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

// Run after the DOM is loaded
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", applyPaymentLinks);
} else {
  applyPaymentLinks();
}