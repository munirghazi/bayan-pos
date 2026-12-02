import { forwardRef, useEffect, useState, useMemo } from 'react';
import QRCode from 'qrcode';
import { SarIcon } from './SarIcon';
import { getZATCASettings } from '../utils/zatca';
import { getPOSSettings } from '../utils/posSettings';
import { fmtDateTime } from '../utils/datetime';

const paymentMethodAr = {
  cash: 'نقدي',
  card: 'شبكة',
  transfer: 'تحويل بنكي',
};

const money = (v) => Number(v || 0).toFixed(2);

/**
 * Prints exactly what was ISSUED — every figure comes from the stored document
 * (number, VAT, seller identity, QR). Nothing tax-related is recomputed here,
 * so a reprint is identical to the original even after settings change.
 *
 *   type="sale"         sale        → فاتورة ضريبية مبسطة (or فاتورة if not VAT-registered)
 *   type="credit_note"  creditNote  → إشعار دائن, referencing the original invoice
 *   type="donation"     donation    → إيصال تبرع — never a tax invoice, never a QR
 */
const Receipt = forwardRef(({ sale, type = 'sale', donation = null, creditNote = null }, ref) => {
  const now = new Date();
  const branding = getZATCASettings();          // logo / footer / website only
  const posSettings = getPOSSettings();
  const logoUrl = posSettings.logoUrl;

  const doc = type === 'sale' ? sale : type === 'credit_note' ? creditNote : donation;
  const seller = (doc && doc.seller) || {};
  const isTax = type !== 'donation' && !!(doc && doc.is_tax_invoice);
  const qrData = isTax ? doc?.qr_data : null;

  // The QR is drawn as a vector (one path, black squares) so the thermal printer prints every
  // module sharply. Error correction L keeps the dense Phase 2 QR (~750 chars) at ~93 modules;
  // it is sized to ~0.6 mm per module (≈5 printer dots at 203 dpi), max 62 mm of the 72 mm paper.
  const qr = useMemo(() => {
    if (!qrData) return null;
    try {
      const m = QRCode.create(qrData, { errorCorrectionLevel: 'L' }).modules;
      const n = m.size, quiet = 3;
      let d = '';
      for (let r = 0; r < n; r += 1) {
        for (let c = 0; c < n; c += 1) if (m.get(r, c)) d += `M${c + quiet} ${r + quiet}h1v1h-1z`;
      }
      const total = n + 2 * quiet;
      return { d, total, mm: Math.min(62, Math.max(32, Math.round(total * 0.6))) };
    } catch (e) { return null; }
  }, [qrData]);

  if (!doc) return null;

  const title = type === 'donation'
    ? 'إيصال تبرع'
    : type === 'credit_note'
      ? (isTax ? 'إشعار دائن لفاتورة ضريبية مبسطة' : 'إشعار دائن')
      : (isTax ? 'فاتورة ضريبية مبسطة' : 'فاتورة');

  const lines = doc.items || [];

  // Address lines in the order of the national address proof.
  const join = (arr, sep) => arr.filter(Boolean).join(sep);
  const addrAr = [
    join([join([seller.building_number, seller.street_name], ' '), seller.secondary_number || seller.additional_number], ' — '),
    join([seller.district, join([seller.city, seller.postal_code], ' ')], '، '),
    seller.country,
  ].filter(Boolean);
  // English block only when the English address was actually entered (no half lines).
  const hasEn = !!(seller.street_name_en || seller.district_en || seller.city_en);
  const addrEn = !hasEn ? [] : [
    seller.street_name_en && join([join([seller.building_number, seller.street_name_en], ' '), seller.secondary_number || seller.additional_number], ' - '),
    (seller.district_en || seller.city_en) && join([seller.district_en, join([seller.city_en, seller.postal_code], ' ')], ', '),
    seller.country_en,
  ].filter(Boolean);
  // Registration numbers: unified number + the one that fits the organization type.
  const REG = { cr_number: 'س.ت', license_number: 'رقم الترخيص', freelance_doc_number: 'وثيقة العمل الحر' };
  const regs = [
    seller.unified_number && ['الرقم الموحد', seller.unified_number],
    seller.primary_registration && seller[seller.primary_registration] && [REG[seller.primary_registration], seller[seller.primary_registration]],
    !seller.primary_registration && seller.cr_number && [REG.cr_number, seller.cr_number],
  ].filter(Boolean);
  const vatRates = [...new Set(lines.map((l) => Number(l.vat_rate || 0)).filter((r) => r > 0))];

  return (
    <div ref={ref} className="receipt-content bg-white p-6 max-w-sm mx-auto text-sm" dir="rtl" style={{ fontFamily: 'Cairo, sans-serif' }}>
      {/* Header — seller identity as stored on the document */}
      <div className="text-center border-b-2 border-dashed border-gray-400 pb-4 mb-4">
        {logoUrl && (
          <img
            src={logoUrl}
            alt="الشعار"
            style={{ maxHeight: '64px', maxWidth: '180px', margin: '0 auto 8px', objectFit: 'contain' }}
          />
        )}
        <h2 className="text-lg font-bold text-gray-800">{seller.name || '— يرجى ضبط بيانات المنشأة —'}</h2>
        {seller.show_en_address && seller.name_en && <p className="text-gray-600 text-xs" dir="ltr">{seller.name_en}</p>}
        {branding.website && <p className="text-gray-500 text-xs mt-1">{branding.website}</p>}
        {/* National address — Arabic (and English when enabled) */}
        {addrAr.map((line, i) => <p key={i} className="text-gray-500 text-xs">{line}</p>)}
        {seller.short_address && (
          <p className="text-gray-500 text-xs">العنوان المختصر: <span dir="ltr">{seller.short_address}</span></p>
        )}
        {seller.show_en_address && addrEn.map((line, i) => (
          <p key={`en${i}`} className="text-gray-400 text-[10px] leading-tight" dir="ltr">{line}</p>
        ))}
        {!seller.building_number && seller.national_address && (
          <p className="text-gray-500 text-xs">{seller.national_address}</p>
        )}
        {regs.length > 0 && (
          <p className="text-gray-500 text-xs mt-1">
            {regs.map(([label, value], i) => (
              <span key={label}>{i > 0 && ' · '}{label}: <span dir="ltr">{value}</span></span>
            ))}
          </p>
        )}
        {isTax && seller.vat_number && (
          <p className="text-gray-600 text-xs mt-1">الرقم الضريبي: <span dir="ltr">{seller.vat_number}</span></p>
        )}
      </div>

      {/* Title */}
      <div className="text-center mb-3">
        <p className="text-base font-bold" style={type === 'donation' ? { color: '#1a7a4c' } : undefined}>{title}</p>
        {type === 'donation' && doc.status === 'void' && (
          <p className="text-red-600 font-bold text-sm mt-1 border-2 border-red-600 inline-block px-3 rounded">ملغى</p>
        )}
      </div>

      {/* ===== Sale / credit note ===== */}
      {type !== 'donation' && (
        <>
          <div className="text-xs text-gray-600 mb-3 space-y-0.5">
            <div className="flex justify-between">
              <span>{type === 'credit_note' ? 'رقم الإشعار' : 'رقم الفاتورة'}</span>
              <span dir="ltr" className="font-medium">{type === 'credit_note' ? doc.credit_note_number : doc.invoice_number}</span>
            </div>
            <div className="flex justify-between">
              <span>التاريخ والوقت</span>
              <span>{fmtDateTime(doc.issued_at || doc.created_at)}</span>
            </div>
            {doc.customer_name && (
              <div className="flex justify-between">
                <span>العميل</span>
                <span className="font-medium">
                  {doc.customer_name}
                  {doc.customer_phone && <span dir="ltr" className="mr-1 text-gray-500">{doc.customer_phone}</span>}
                </span>
              </div>
            )}
            {type === 'credit_note' && (
              <>
                <div className="flex justify-between">
                  <span>الفاتورة الأصلية</span>
                  <span dir="ltr" className="font-medium">{doc.original_invoice_number}</span>
                </div>
                {doc.original_issued_at && (
                  <div className="flex justify-between">
                    <span>تاريخ الفاتورة الأصلية</span>
                    <span>{fmtDateTime(doc.original_issued_at)}</span>
                  </div>
                )}
                <div className="flex justify-between">
                  <span>سبب الإصدار</span>
                  <span>{doc.reason}</span>
                </div>
              </>
            )}
          </div>

          <table className="w-full text-xs mb-3">
            <thead>
              <tr className="border-b border-gray-300">
                <th className="text-right py-1">الصنف</th>
                <th className="text-center py-1">الكمية</th>
                <th className="text-center py-1">السعر</th>
                <th className="text-left py-1">المجموع</th>
              </tr>
            </thead>
            <tbody>
              {lines.map((item, idx) => (
                <tr key={idx} className="border-b border-gray-200">
                  <td className="py-1">
                    {item.product_name}
                    {isTax && item.is_tax_exempt && (
                      <span className="text-gray-400 mr-1" style={{ fontSize: '9px' }}>(معفى)</span>
                    )}
                  </td>
                  <td className="text-center py-1">{item.quantity}{item.uom_name ? ` ${item.uom_name}` : ''}</td>
                  <td className="text-center py-1">{money(item.price)}</td>
                  <td className="text-left py-1">{money(item.line_total ?? item.quantity * item.price)}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <div className="border-t-2 border-dashed border-gray-400 pt-3 space-y-1">
            {isTax && (
              <>
                <div className="flex justify-between text-xs text-gray-600">
                  <span>الإجمالي غير شامل الضريبة</span>
                  <span>{money(doc.subtotal)} <SarIcon size={11} /></span>
                </div>
                {Number(doc.exempt_amount) > 0 && (
                  <div className="flex justify-between text-xs text-gray-500">
                    <span>منه أصناف معفاة</span>
                    <span>{money(doc.exempt_amount)} <SarIcon size={11} /></span>
                  </div>
                )}
                <div className="flex justify-between text-xs text-gray-600">
                  <span>ضريبة القيمة المضافة{vatRates.length === 1 ? ` (${vatRates[0]}%)` : ''}</span>
                  <span>{money(doc.vat_amount)} <SarIcon size={11} /></span>
                </div>
                {Math.abs(Number(doc.total) - Number(doc.subtotal) - Number(doc.vat_amount)) >= 0.005 && (
                  <div className="flex justify-between text-xs text-gray-500">
                    <span>فرق التقريب</span>
                    <span dir="ltr">{(Number(doc.total) - Number(doc.subtotal) - Number(doc.vat_amount)).toFixed(2)}</span>
                  </div>
                )}
              </>
            )}
            <div className="flex justify-between font-bold text-base pt-1 border-t border-gray-200">
              <span>{type === 'credit_note' ? 'المبلغ المسترد' : isTax ? 'الإجمالي شامل الضريبة' : 'الإجمالي'}</span>
              <span>{money(doc.total)} <SarIcon size={14} /></span>
            </div>
            {type === 'sale' && (
              <div className="mt-1 space-y-0.5">
                {(doc.payments && doc.payments.length ? doc.payments : [{ method: doc.payment_method, amount: doc.total, card_ref: doc.card_ref }]).map((p, i) => (
                  <div key={i} className="flex justify-between text-xs text-gray-500">
                    <span>
                      {paymentMethodAr[p.method] || p.method}
                      {p.card_ref ? <span dir="ltr"> ({p.card_ref})</span> : null}
                    </span>
                    <span>{money(p.method === 'cash' && p.tendered ? p.tendered : p.amount)}</span>
                  </div>
                ))}
                {Number(doc.change_given) > 0 && (
                  <div className="flex justify-between text-xs text-gray-600 font-medium">
                    <span>الباقي للعميل</span>
                    <span>{money(doc.change_given)}</span>
                  </div>
                )}
              </div>
            )}
            {type === 'credit_note' && doc.refund_method && (
              <div className="flex justify-between text-xs text-gray-500 mt-1">
                <span>طريقة الاسترداد</span>
                <span>{paymentMethodAr[doc.refund_method] || doc.refund_method}</span>
              </div>
            )}
          </div>

          {qrData && (
            <div className="text-center mt-4 pt-3 border-t border-dashed border-gray-300">
              <div data-qr-slot data-qr={qrData} style={{ display: 'inline-block', background: '#fff', lineHeight: 0 }}>
                {qr && (
                  <svg xmlns="http://www.w3.org/2000/svg" viewBox={`0 0 ${qr.total} ${qr.total}`}
                    shapeRendering="crispEdges" role="img" aria-label="ZATCA QR"
                    style={{ width: `${qr.mm}mm`, height: `${qr.mm}mm`, maxWidth: '100%', display: 'block', background: '#fff' }}>
                    <path d={qr.d} fill="#000" />
                  </svg>
                )}
              </div>
            </div>
          )}
        </>
      )}

      {/* ===== Donation receipt ===== */}
      {type === 'donation' && (
        <div className="space-y-2 text-sm">
          <div className="flex justify-between">
            <span className="text-gray-600">رقم الإيصال:</span>
            <span className="font-medium" dir="ltr">{doc.receipt_number}</span>
          </div>
          {doc.donor_name && (
            <div className="flex justify-between">
              <span className="text-gray-600">اسم المتبرع:</span>
              <span className="font-medium">{doc.donor_name}</span>
            </div>
          )}
          <div className="flex justify-between">
            <span className="text-gray-600">المبلغ:</span>
            <span className="font-bold text-lg">{money(doc.amount)} <SarIcon size={16} /></span>
          </div>
          <div className="flex justify-between">
            <span className="text-gray-600">طريقة الدفع:</span>
            <span>{paymentMethodAr[doc.payment_method] || doc.payment_method}</span>
          </div>
          {doc.card_ref && (
            <div className="flex justify-between">
              <span className="text-gray-600">رمز العملية:</span>
              <span dir="ltr">{doc.card_ref}</span>
            </div>
          )}
          {doc.note && (
            <div className="flex justify-between">
              <span className="text-gray-600">ملاحظة:</span>
              <span>{doc.note}</span>
            </div>
          )}
          <div className="flex justify-between text-xs text-gray-500">
            <span>التاريخ:</span>
            <span>{fmtDateTime(doc.issued_at || doc.created_at)}</span>
          </div>
          {doc.status === 'void' && doc.void_reason && (
            <div className="flex justify-between text-xs text-red-600">
              <span>سبب الإلغاء:</span>
              <span>{doc.void_reason}</span>
            </div>
          )}
          <p className="text-center text-xs text-gray-500 mt-3 pt-2 border-t border-dashed border-gray-300">
            هذا الإيصال ليس فاتورة ضريبية
          </p>
        </div>
      )}

      {/* Footer */}
      <div className="text-center mt-6 pt-4 border-t-2 border-dashed border-gray-400">
        <p className="text-xs text-gray-500">{seller.thanks || 'جزاكم الله خيراً'}</p>
        {branding.receiptFooter && (
          <p className="text-xs text-gray-500 mt-1 whitespace-pre-line">{branding.receiptFooter}</p>
        )}
        <p className="text-[10px] text-gray-400 mt-1">طُبع: {fmtDateTime(now)}</p>
        {branding.showPoweredBy !== false && (
          <p className="text-[10px] text-gray-300 mt-2">مشغّل بواسطة سهل</p>
        )}
      </div>
    </div>
  );
});

Receipt.displayName = 'Receipt';

export default Receipt;
