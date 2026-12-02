# Shop

Live at `https://ruizjohn37-arch.github.io/shop/`. One page that sells all three kinds of products. You never ship anything yourself.

Products are listed in `products.json`. A product shows on the page only when it has `"live": true` and a real `buy_url`. Until then, the page says "New products are coming soon."

## Product fields

| Field | What to put |
|---|---|
| `live` | `true` to show it, `false` to hide it |
| `type` | `digital`, `merch` or `dropship` |
| `name`, `description` | What shoppers see |
| `price` | Number, e.g. `19` or `24.99`. Must match the price on the checkout page |
| `image` | Image URL, or a file in this folder like `shirt.jpg`. Leave `""` for an icon |
| `buy_url` | The checkout link (see below) |
| `button` | Button text, e.g. `Buy & download` |

## 1. Digital products (free to run, best profit)

1. Make the product: a PDF, a template or a spreadsheet. Upload it to Google Drive and set sharing to "Anyone with the link."
2. Open a free Stripe account at stripe.com and connect your bank.
3. In Stripe: **Product catalog → Add product**, then **Payment Links → New**.
4. Under **After payment**, choose **Don't show confirmation page → redirect to your website** and paste the Google Drive link. Buyers land on the download right after paying.
5. Copy the payment link (`https://buy.stripe.com/...`) into `buy_url` and set `live` to `true`.

Stripe charges about 2.9% + 30¢ per sale. No monthly fee.

## 2. Print-on-demand merch (no inventory)

1. Open a free Printify account at printify.com.
2. Make a product (shirt, hat, mug) and upload your design.
3. Publish it to Printify's free **Pop-Up Store**. Printify handles checkout, printing and shipping.
4. Copy the product's Pop-Up Store link into `buy_url` and set `live` to `true`.

You keep the difference between your price and Printify's cost.

## 3. Dropshipping

This needs a Shopify store (about $39/month) plus a supplier app such as DSers or Spocket. Add the product in Shopify, then copy its product page link into `buy_url`.

Before you sell anything, order one yourself to check quality and shipping time. You handle refunds and complaints.

## Rules

- Only list a price that matches the checkout page.
- Don't make claims you can't back up, like "results guaranteed."
- Sales are taxable income. Stripe and Printify send tax forms.
