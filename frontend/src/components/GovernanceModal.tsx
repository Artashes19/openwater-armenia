import React, { useEffect, useState } from 'react';
import {
  fetchWaterLedger,
  simulatePermitImpact,
  waterLedgerCsvUrl,
} from '../api';
import type { Lang } from '../i18n';
import type { PermitImpactResponse, WaterLedgerResponse } from '../types';

interface GovernanceModalProps {
  openTab: 'ledger' | 'permit' | null;
  lang: Lang;
  onClose: () => void;
  onSwitchTab: (tab: 'ledger' | 'permit') => void;
  onSelectFeature: (id: string) => void;
}

const YEREVAN_DISTRICTS = [
  'Ajapnyak',
  'Arabkir',
  'Avan',
  'Davtashen',
  'Erebuni',
  'Kanaker-Zeytun',
  'Kentron',
  'Malatia-Sebastia',
  'Nor Nork',
  'Nork-Marash',
  'Nubarashen',
  'Shengavit',
];

export const GovernanceModal: React.FC<GovernanceModalProps> = ({
  openTab,
  lang,
  onClose,
  onSwitchTab,
  onSelectFeature,
}) => {
  const [targetLossPct, setTargetLossPct] = useState(25);
  const [ledger, setLedger] = useState<WaterLedgerResponse | null>(null);
  const [ledgerLoading, setLedgerLoading] = useState(false);

  const [district, setDistrict] = useState('Shengavit');
  const [apartments, setApartments] = useState('350');
  const [commercialFactor, setCommercialFactor] = useState('1.1');
  const [simResult, setSimResult] = useState<PermitImpactResponse | null>(null);
  const [simError, setSimError] = useState<string | null>(null);
  const [simLoading, setSimLoading] = useState(false);

  useEffect(() => {
    if (openTab !== 'ledger') return;
    let cancelled = false;
    setLedgerLoading(true);
    fetchWaterLedger(2023, targetLossPct)
      .then((res) => {
        if (!cancelled) setLedger(res);
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setLedgerLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [openTab, targetLossPct]);

  if (!openTab) return null;

  const runSimulation = async (e: React.FormEvent) => {
    e.preventDefault();
    setSimError(null);
    const aptCount = Number.parseInt(apartments, 10);
    if (!Number.isFinite(aptCount) || aptCount <= 0) {
      setSimError('Enter a valid positive number of apartments.');
      return;
    }
    setSimLoading(true);
    try {
      const res = await simulatePermitImpact({
        district,
        apartments: aptCount,
        commercial_factor: Number.parseFloat(commercialFactor) || 1.0,
      });
      setSimResult(res);
    } catch (err: unknown) {
      setSimError(err instanceof Error ? err.message : String(err));
    } finally {
      setSimLoading(false);
    }
  };

  const latestNat = ledger?.national_balance_history[ledger.national_balance_history.length - 1];

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" id="governance-modal">
      <div className="modal-card">
        <header className="modal-header">
          <div>
            <h2>
              {lang === 'hy'
                ? 'Ջրային ռեսուրսների կառավարման կենտրոն'
                : 'Government Water Resource Management Console'}
            </h2>
            <p className="muted tiny">
              RA Water Committee · Ministry of Environment · Yerevan Municipality · Armstat
            </p>
          </div>
          <div className="modal-tabs">
            <button
              id="gov-tab-ledger"
              type="button"
              className={openTab === 'ledger' ? 'tab-btn active' : 'tab-btn'}
              onClick={() => onSwitchTab('ledger')}
            >
              {lang === 'hy' ? 'Ջրի կորուստների հաշվեկշիռ' : 'National & Marz Water Ledger'}
            </button>
            <button
              id="gov-tab-permit"
              type="button"
              className={openTab === 'permit' ? 'tab-btn active' : 'tab-btn'}
              onClick={() => onSwitchTab('permit')}
            >
              {lang === 'hy' ? 'Նոր թույլտվության ստուգիչ' : 'Pre-Permit Impact Checker'}
            </button>
            <button
              id="gov-modal-close"
              type="button"
              className="icon-button"
              aria-label="Close console"
              onClick={onClose}
            >
              ×
            </button>
          </div>
        </header>

        <div className="modal-body">
          {openTab === 'ledger' && (
            <>
              {ledgerLoading && !ledger && <p className="muted">Loading official water ledger…</p>}
              {ledger && (
                <>
                  <div className="kpi-grid">
                    <div className="kpi-card">
                      <div className="kpi-label">Armstat {latestNat?.year ?? 2025} Abstraction</div>
                      <div className="kpi-val">
                        {latestNat?.water_abstraction_mcm?.toLocaleString() ?? '—'} mln m³
                      </div>
                      <div className="kpi-sub">
                        Transit loss: {latestNat?.water_transit_loss_mcm ?? '—'} mln m³ (
                        {latestNat?.water_transit_loss_pct ?? '—'}%)
                      </div>
                    </div>

                    <div className="kpi-card kpi-warn">
                      <div className="kpi-label">Lake Sevan Legal Gap</div>
                      <div className="kpi-val">
                        {ledger.sevan_compliance.legal_compliance_gap_m !== undefined
                          ? `${ledger.sevan_compliance.legal_compliance_gap_m > 0 ? '+' : ''}${ledger.sevan_compliance.legal_compliance_gap_m} m`
                          : '—'}
                      </div>
                      <div className="kpi-sub">
                        {ledger.sevan_compliance.latest_level_m} m vs{' '}
                        {ledger.sevan_compliance.required_level_m} m required
                      </div>
                    </div>

                    <div className="kpi-card kpi-good">
                      <div className="kpi-label">
                        Recoverable Water (Target ≤{targetLossPct}%)
                      </div>
                      <div className="kpi-val">
                        +{ledger.national_summary.total_recoverable_at_target_mcm} mln m³/yr
                      </div>
                      <div className="kpi-sub">Deterministic marz-rehab policy scenario</div>
                    </div>

                    <div className="kpi-card">
                      <div className="kpi-label">2020–2026 Residential Load</div>
                      <div className="kpi-val">
                        {ledger.national_summary.total_mapped_residential_demand_mcm_year} mln m³/yr
                      </div>
                      <div className="kpi-sub">
                        {ledger.national_summary.total_mapped_developments} complexes (
                        {ledger.national_summary.share_of_yerevan_2023_drinking_pct}% of Yerevan drinking)
                      </div>
                    </div>
                  </div>

                  <div className="ledger-toolbar">
                    <label className="slider-label">
                      <span>Rehabilitation Target Transit Loss (%): <strong>{targetLossPct}%</strong></span>
                      <input
                        id="target-loss-slider"
                        type="range"
                        min={10}
                        max={45}
                        step={5}
                        value={targetLossPct}
                        onChange={(e) => setTargetLossPct(Number(e.target.value))}
                      />
                    </label>
                    <a
                      id="ledger-csv-download"
                      className="export-btn"
                      href={waterLedgerCsvUrl(2023, targetLossPct)}
                      download
                    >
                      Download Regulatory Ledger CSV ↓
                    </a>
                  </div>

                  <div className="ledger-columns">
                    <div>
                      <h3>Armstat 2023 Marz Transit-Loss Leaderboard</h3>
                      <table className="gov-table">
                        <thead>
                          <tr>
                            <th>Marz</th>
                            <th className="num">Abstracted</th>
                            <th className="num">Lost</th>
                            <th className="num">Loss %</th>
                            <th className="num">Recoverable</th>
                          </tr>
                        </thead>
                        <tbody>
                          {ledger.marz_ledger.map((m) => (
                            <tr key={m.feature_id}>
                              <td>
                                <button
                                  type="button"
                                  className="link-button"
                                  onClick={() => {
                                    onSelectFeature(m.feature_id);
                                    onClose();
                                  }}
                                >
                                  {m.name}
                                </button>
                              </td>
                              <td className="num">{m.water_abstraction_mcm ?? '—'}</td>
                              <td className="num">{m.water_transit_loss_mcm ?? '—'}</td>
                              <td className="num strong-red">
                                {m.water_transit_loss_pct !== null
                                  ? `${m.water_transit_loss_pct.toFixed(1)}%`
                                  : '—'}
                              </td>
                              <td className="num strong-green">
                                {m.recoverable_at_target_mcm > 0
                                  ? `+${m.recoverable_at_target_mcm.toFixed(1)}`
                                  : '0.0'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    <div>
                      <h3>Yerevan 12 Districts — Demand, Supply Source & Cutoff Risk</h3>
                      <table className="gov-table">
                        <thead>
                          <tr>
                            <th>District</th>
                            <th>Primary Veolia Source</th>
                            <th className="num">Complexes</th>
                            <th className="num">SNiP mcm/yr</th>
                            <th>Risk</th>
                          </tr>
                        </thead>
                        <tbody>
                          {ledger.yerevan_districts.map((d) => (
                            <tr key={d.feature_id}>
                              <td>
                                <button
                                  type="button"
                                  className="link-button"
                                  onClick={() => {
                                    onSelectFeature(d.feature_id);
                                    onClose();
                                  }}
                                >
                                  {d.name_en}
                                </button>
                              </td>
                              <td className="tiny">
                                {d.primary_supply_sources.map((s) => s.name).join(', ') || 'Municipal grid'}
                              </td>
                              <td className="num">{d.residential_developments_count}</td>
                              <td className="num">{d.residential_demand_norm_mcm_year.toFixed(3)}</td>
                              <td>
                                <span className={`risk-pill risk-${d.cutoff_risk_level}`}>
                                  {d.cutoff_risk_level}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      <p className="muted tiny" style={{ marginTop: 6 }}>
                        + Greater Yerevan Kotayk Ring ({ledger.greater_yerevan_kotayk_ring.developments_count}{' '}
                        complexes, {ledger.greater_yerevan_kotayk_ring.apartments_est.toLocaleString()}{' '}
                        apts, {ledger.greater_yerevan_kotayk_ring.demand_norm_mcm_year} mln m³/yr norm).
                      </p>
                    </div>
                  </div>

                  <div className="provenance-notice">
                    <strong>Regulatory Caveats:</strong> {ledger.limitations.join(' ')}
                  </div>
                </>
              )}
            </>
          )}

          {openTab === 'permit' && (
            <div className="permit-sim-grid">
              <form className="permit-form" onSubmit={(e) => void runSimulation(e)}>
                <h3>Pre-Permit Water Load Assessment (SNiP 2.04.02-84)</h3>
                <p className="muted small">
                  Evaluate the cumulative water demand, peak-hour flow, trunk supply source, and
                  cutoff stress before approving a new multi-apartment residential construction permit.
                </p>

                <label className="form-field">
                  <span>Yerevan Administrative District</span>
                  <select
                    id="sim-district"
                    value={district}
                    onChange={(e) => setDistrict(e.target.value)}
                  >
                    {YEREVAN_DISTRICTS.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="form-field">
                  <span>Proposed Apartments</span>
                  <input
                    id="sim-apartments"
                    type="number"
                    min={1}
                    max={50000}
                    value={apartments}
                    onChange={(e) => setApartments(e.target.value)}
                  />
                </label>

                <label className="form-field">
                  <span>Commercial / Amenities Multiplier (1.0 = pure residential, 1.3 = pools/retail)</span>
                  <input
                    id="sim-factor"
                    type="number"
                    step="0.05"
                    min={1.0}
                    max={2.0}
                    value={commercialFactor}
                    onChange={(e) => setCommercialFactor(e.target.value)}
                  />
                </label>

                <button
                  id="sim-run-btn"
                  type="submit"
                  className="primary-btn"
                  disabled={simLoading}
                >
                  {simLoading ? 'Calculating…' : 'Evaluate Permit Water Impact'}
                </button>
                {simError && <p className="error small">{simError}</p>}
              </form>

              <div className="permit-result" id="permit-sim-result">
                {!simResult && (
                  <p className="muted small">
                    Submit proposed project parameters to view SNiP water demand, primary Veolia
                    supply feeder, and regulatory stress advisory.
                  </p>
                )}

                {simResult && (
                  <>
                    <div className={`advisory-banner advisory-${simResult.advisory.level}`}>
                      <strong>{simResult.advisory.summary}</strong>
                    </div>

                    <div className="kpi-grid" style={{ gridTemplateColumns: 'repeat(2, 1fr)' }}>
                      <div className="kpi-card">
                        <div className="kpi-label">Proposed Annual Demand (SNiP)</div>
                        <div className="kpi-val">
                          {simResult.proposed_project.water_demand_norm_m3_year.toLocaleString()} m³/yr
                        </div>
                        <div className="kpi-sub">
                          {simResult.proposed_project.planned_residents.toLocaleString()} est. residents
                        </div>
                      </div>
                      <div className="kpi-card">
                        <div className="kpi-label">Continuous / Peak-Hour Flow</div>
                        <div className="kpi-val">
                          {simResult.proposed_project.water_demand_norm_l_s} /{' '}
                          {simResult.proposed_project.peak_hour_demand_l_s} l/s
                        </div>
                        <div className="kpi-sub">SNiP peak factor K=1.4</div>
                      </div>
                      <div className="kpi-card">
                        <div className="kpi-label">Post-Permit District Load</div>
                        <div className="kpi-val">
                          {simResult.district_cumulative.post_permit_demand_norm_mcm_year} mln m³/yr
                        </div>
                        <div className="kpi-sub">
                          {simResult.district_cumulative.post_permit_share_of_yerevan_drinking_pct}% of
                          Yerevan official drinking water
                        </div>
                      </div>
                      <div className="kpi-card">
                        <div className="kpi-label">Primary Veolia Feeder</div>
                        <div className="kpi-val" style={{ fontSize: 14 }}>
                          {simResult.district.primary_supply_sources
                            .map((s) => s.name)
                            .join(', ') || 'Municipal network'}
                        </div>
                        <div className="kpi-sub">
                          Sewerage gap polygons: {simResult.district.sewerage_service_gap_polygons}
                        </div>
                      </div>
                    </div>

                    <div className="provenance-notice">
                      <strong>Engineering Notice:</strong> {simResult.caveats.join(' ')}
                    </div>
                  </>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
