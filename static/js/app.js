const { useEffect, useMemo, useState } = React;

function formatPaise(amount) {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format((amount || 0) / 100);
}

function App() {
  const [merchants, setMerchants] = useState([]);
  const [merchantId, setMerchantId] = useState("");
  const [dashboard, setDashboard] = useState(null);
  const [amount, setAmount] = useState("");
  const [bankAccountId, setBankAccountId] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [message, setMessage] = useState(null);

  async function loadMerchants() {
    const response = await fetch("/api/v1/merchants");
    const data = await response.json();
    setMerchants(data.merchants || []);
    if (!merchantId && data.merchants?.length) {
      setMerchantId(String(data.merchants[0].id));
      setBankAccountId(String(data.merchants[0].bank_accounts[0]?.id || ""));
    }
  }

  async function loadDashboard(selectedMerchantId) {
    if (!selectedMerchantId) return;
    const response = await fetch(`/api/v1/dashboard?merchant_id=${selectedMerchantId}`);
    const data = await response.json();
    setDashboard(data);
    if (!bankAccountId && data.bank_accounts?.length) {
      setBankAccountId(String(data.bank_accounts[0].id));
    }
  }

  useEffect(() => {
    loadMerchants();
  }, []);

  useEffect(() => {
    if (!merchantId) return;
    loadDashboard(merchantId);
    const timer = setInterval(() => loadDashboard(merchantId), 5000);
    return () => clearInterval(timer);
  }, [merchantId]);

  const selectedMerchant = useMemo(
    () => merchants.find((merchant) => String(merchant.id) === String(merchantId)),
    [merchantId, merchants]
  );

  async function handleSubmit(event) {
    event.preventDefault();
    setSubmitting(true);
    setMessage(null);

    const key = crypto.randomUUID();
    const response = await fetch("/api/v1/payouts", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": key,
        "X-Merchant-Id": merchantId,
      },
      body: JSON.stringify({
        amount_paise: Number(amount),
        bank_account_id: Number(bankAccountId),
      }),
    });

    const payload = await response.json();
    if (response.ok) {
      setMessage({ type: "success", text: `Payout ${payload.payout.reference} created.` });
      setAmount("");
    } else {
      setMessage({ type: "error", text: payload.detail || "Request failed." });
    }

    setSubmitting(false);
    loadDashboard(merchantId);
  }

  return (
    <div className="mx-auto max-w-7xl px-4 py-8 sm:px-6 lg:px-8">
      <div className="mb-8 rounded-[32px] border border-white/60 bg-white/75 p-8 shadow-glow backdrop-blur">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <p className="text-sm font-semibold uppercase tracking-[0.3em] text-sea">Playto Payout Engine</p>
            <h1 className="mt-3 text-4xl font-black tracking-tight text-ink sm:text-5xl">Merchant balance, payout holds, and retry-safe processing.</h1>
            <p className="mt-3 max-w-2xl text-sm text-slate-600 sm:text-base">Balances come from integer paise ledger entries. Payout requests are idempotent, background processed, and polled live from the dashboard.</p>
          </div>
          <div className="w-full max-w-xs rounded-3xl bg-ink p-5 text-white">
            <label className="text-xs uppercase tracking-[0.25em] text-slate-300">Merchant</label>
            <select
              className="mt-3 w-full rounded-2xl border border-white/10 bg-white/10 px-4 py-3 text-sm text-white outline-none"
              value={merchantId}
              onChange={(event) => {
                setMerchantId(event.target.value);
                const merchant = merchants.find((item) => String(item.id) === event.target.value);
                setBankAccountId(String(merchant?.bank_accounts[0]?.id || ""));
              }}
            >
              {merchants.map((merchant) => (
                <option key={merchant.id} value={merchant.id} className="text-ink">
                  {merchant.name}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {dashboard && (
        <div className="grid gap-6 lg:grid-cols-[1.2fr,0.8fr]">
          <section className="space-y-6">
            <div className="grid gap-4 sm:grid-cols-3">
              <BalanceCard label="Available" value={dashboard.balances.available_balance} accent="bg-sea" />
              <BalanceCard label="Held" value={dashboard.balances.held_balance} accent="bg-amber-500" />
              <BalanceCard label="Net" value={dashboard.balances.total_balance} accent="bg-coral" />
            </div>

            <div className="rounded-[28px] border border-slate-200 bg-white/80 p-6 shadow-glow backdrop-blur">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-xl font-bold text-ink">Recent ledger activity</h2>
                  <p className="text-sm text-slate-500">Credits, payout holds, completions, and refunds.</p>
                </div>
              </div>
              <div className="mt-5 overflow-x-auto">
                <table className="min-w-full text-left text-sm">
                  <thead className="text-slate-500">
                    <tr>
                      <th className="pb-3">Type</th>
                      <th className="pb-3">Available delta</th>
                      <th className="pb-3">Held delta</th>
                      <th className="pb-3">Description</th>
                    </tr>
                  </thead>
                  <tbody>
                    {dashboard.recent_ledger_entries.map((entry) => (
                      <tr key={entry.id} className="border-t border-slate-100">
                        <td className="py-3 font-medium capitalize">{entry.entry_type.replaceAll("_", " ")}</td>
                        <td className="py-3">{formatPaise(entry.available_delta_paise)}</td>
                        <td className="py-3">{formatPaise(entry.held_delta_paise)}</td>
                        <td className="py-3 text-slate-500">{entry.description}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </section>

          <section className="space-y-6">
            <div className="rounded-[28px] border border-slate-200 bg-white/85 p-6 shadow-glow">
              <h2 className="text-xl font-bold text-ink">Request payout</h2>
              <p className="mt-1 text-sm text-slate-500">Each submit sends a fresh UUID idempotency key from the browser.</p>
              <form className="mt-5 space-y-4" onSubmit={handleSubmit}>
                <div>
                  <label className="text-sm font-medium text-slate-700">Bank account</label>
                  <select
                    className="mt-2 w-full rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 outline-none"
                    value={bankAccountId}
                    onChange={(event) => setBankAccountId(event.target.value)}
                  >
                    {(selectedMerchant?.bank_accounts || []).map((account) => (
                      <option key={account.id} value={account.id}>
                        {account.label} •••• {account.account_number_last4}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="text-sm font-medium text-slate-700">Amount (paise)</label>
                  <input
                    className="mt-2 w-full rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 outline-none"
                    type="number"
                    min="1"
                    value={amount}
                    onChange={(event) => setAmount(event.target.value)}
                    placeholder="6000"
                    required
                  />
                </div>
                <button
                  className="w-full rounded-2xl bg-ink px-4 py-3 font-semibold text-white transition hover:translate-y-[-1px] disabled:opacity-60"
                  disabled={submitting}
                >
                  {submitting ? "Submitting..." : "Create payout request"}
                </button>
              </form>
              {message && (
                <div className={`mt-4 rounded-2xl px-4 py-3 text-sm ${message.type === "success" ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700"}`}>
                  {message.text}
                </div>
              )}
            </div>

            <div className="rounded-[28px] border border-slate-200 bg-white/80 p-6 shadow-glow backdrop-blur">
              <h2 className="text-xl font-bold text-ink">Payout history</h2>
              <p className="mt-1 text-sm text-slate-500">Auto-refreshes every 5 seconds.</p>
              <div className="mt-5 space-y-3">
                {dashboard.payouts.map((payout) => (
                  <div key={payout.id} className="rounded-2xl border border-slate-100 bg-slate-50/80 p-4">
                    <div className="flex items-center justify-between gap-3">
                      <div>
                        <p className="font-semibold text-ink">{formatPaise(payout.amount_paise)}</p>
                        <p className="text-xs text-slate-500">{payout.bank_account_label} •••• {payout.bank_account_last4}</p>
                      </div>
                      <span className={`rounded-full px-3 py-1 text-xs font-semibold uppercase tracking-[0.2em] ${statusClasses[payout.status] || "bg-slate-200 text-slate-700"}`}>
                        {payout.status}
                      </span>
                    </div>
                    <p className="mt-2 text-xs text-slate-500">Ref {payout.reference}</p>
                    {payout.failure_reason && <p className="mt-2 text-xs text-rose-600">{payout.failure_reason}</p>}
                  </div>
                ))}
              </div>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}

function BalanceCard({ label, value, accent }) {
  return (
    <div className="rounded-[28px] border border-white/60 bg-white/80 p-5 shadow-glow backdrop-blur">
      <div className={`h-2 w-20 rounded-full ${accent}`}></div>
      <p className="mt-4 text-sm uppercase tracking-[0.2em] text-slate-500">{label}</p>
      <p className="mt-2 text-3xl font-black text-ink">{formatPaise(value)}</p>
    </div>
  );
}

const statusClasses = {
  pending: "bg-sky-100 text-sky-700",
  processing: "bg-amber-100 text-amber-700",
  completed: "bg-emerald-100 text-emerald-700",
  failed: "bg-rose-100 text-rose-700",
};

ReactDOM.createRoot(document.getElementById("root")).render(<App />);
