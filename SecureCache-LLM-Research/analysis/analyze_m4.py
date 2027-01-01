"""Reproduce descriptive M4 summaries and publication figures from the three CSVs.

Usage: python analyze_m4.py --input results/m4 --out results/m4/analysis
Requires pandas, numpy, matplotlib. Does not access raw requests or the network.
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

POLICIES = ["A", "B", "C"]
COLORS = dict(A="#7C8799", B="#2475B8", C="#16866B")
LABELS = dict(A="A  Disabled", B="B  Shared", C="C  Isolated")
METRICS = ["ttft_ms_p50", "ttft_ms_p95", "ttft_ms_p99", "latency_ms_p50",
           "latency_ms_p95", "latency_ms_p99", "requests_per_second", "output_tokens_per_second"]
SCENARIOS = [(2, 0), (2, 75), (8, 0), (8, 75)]
STAGES = ["tenant1_cold", "tenant1_repeat", "tenant2_first", "tenant2_repeat"]
STAGE_LABELS = ["T1 first", "T1 repeat", "T2 first", "T2 repeat"]

def require(ok, message):
    if not ok:
        raise ValueError(message)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    p = pd.read_csv(args.input / "performance_summary.csv")
    i = pd.read_csv(args.input / "isolation_summary.csv")
    t = pd.read_csv(args.input / "timing_summary.csv")
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    index = ["tenant_count", "shared_prefix_pct", "repeat"]
    require(len(p) == 36 and p.valid.all() and (p.successful_requests == 30).all()
            and (p.failed_requests == 0).all() and (p.backend_completed == 30).all()
            and (p.backend_aborted_or_error == 0).all(), "Invalid performance observations")
    require(set(zip(p.tenant_count,p.shared_prefix_pct,p.repeat,p.condition)) ==
            {(n,o,r,c) for n,o in SCENARIOS for r in range(3) for c in POLICIES}
            and (p.groupby(index).manifest_sha256.nunique() == 1).all(),
            "Performance conditions are not matched")
    require(len(i) == 120 and i.valid.all() and (i.backend_completed == 1).all()
            and (i.backend_aborted_or_error == 0).all()
            and set(zip(i.condition,i.repeat,i.stage)) ==
            {(c,r,s) for c in POLICIES for r in range(10) for s in STAGES}
            and ((i.cached_tokens > 0) == i.expected_reuse).all(), "Invalid isolation observations")
    require(len(t) == 15 and (t.pairs == 10).all() and t.auc_matched_faster.between(0,1).all()
            and set(zip(t.policy,t.repeat)) == {(c,r) for c in POLICIES for r in range(5)},
            "Invalid timing summaries")
    require((p.cached_tokens <= p.queried_tokens).all()
            and (p.loc[p.condition=="A", "cached_tokens"] == 0).all(), "Invalid cache counters")
    pgroup = p.groupby("condition")
    overall = pgroup[METRICS].mean().add_suffix("_mean")
    overall = overall.join(pgroup[METRICS].std().add_suffix("_sd"))
    sums = pgroup[["successful_requests","queried_tokens","cached_tokens"]].sum()
    overall = overall.join(sums)
    overall["cache_hit_rate"] = overall.cached_tokens / overall.queried_tokens.replace(0,np.nan)
    overall.to_csv(out/"overall_performance.csv")
    group = p.groupby(["tenant_count","shared_prefix_pct","condition"])
    scenario = group[METRICS].mean().add_suffix("_mean").join(group[METRICS].std().add_suffix("_sd"))
    scenario = scenario.join(group[["cached_tokens","queried_tokens"]].sum())
    scenario["cache_hit_rate"] = scenario.cached_tokens / scenario.queried_tokens.replace(0,np.nan)
    scenario.to_csv(out/"scenario_performance.csv")
    wide = p.pivot(index=index, columns="condition", values=METRICS)
    paired = pd.DataFrame(index=wide.index)
    for m in METRICS:
        paired[m+"_C_minus_B"] = wide[m]["C"] - wide[m]["B"]
        paired[m+"_C_vs_B_pct"] = 100 * paired[m+"_C_minus_B"] / wide[m]["B"]
    paired.to_csv(out/"paired_performance_effects.csv")
    paired.agg(["mean","std","min","max"]).T.to_csv(out/"paired_effect_summary.csv")
    iso = i.groupby(["condition","stage"]).agg(
        n=("cached_tokens","size"), min_hits=("cached_tokens","min"),
        max_hits=("cached_tokens","max"), mean_hits=("cached_tokens","mean"),
        positive_reuse=("cached_tokens",lambda x: int((x>0).sum())),
        ttft_median_ms=("ttft_ms","median"), latency_median_ms=("latency_ms","median"))
    iso.to_csv(out/"isolation_by_stage.csv")
    timing = t.groupby("policy").agg(
        mean_auc=("auc_matched_faster","mean"), sd_auc=("auc_matched_faster","std"),
        min_auc=("auc_matched_faster","min"), max_auc=("auc_matched_faster","max"),
        median_paired_difference_ms=("paired_ttft_difference_median_ms","median"),
        min_paired_difference_ms=("paired_ttft_difference_median_ms","min"),
        max_paired_difference_ms=("paired_ttft_difference_median_ms","max"))
    timing.to_csv(out/"timing_by_policy.csv")
    plt.rcParams.update({"font.size":10,"axes.spines.top":False,"axes.spines.right":False,
                        "figure.facecolor":"white","axes.facecolor":"white","svg.fonttype":"none"})
    def save(fig,name):
        fig.savefig(out/(name+".png"),dpi=220,bbox_inches="tight")
        fig.savefig(out/(name+".svg"),bbox_inches="tight",metadata={"Date": None})
        plt.close(fig)
    def format_ax(ax, ylabel):
        ax.set_ylabel(ylabel)
        ax.grid(axis="y",alpha=.2)
        ax.set_axisbelow(True)
    x = np.arange(4)
    names = ["2 tenants\n0% overlap","2 tenants\n75% overlap","8 tenants\n0% overlap","8 tenants\n75% overlap"]
    fig, axs = plt.subplots(2,3,figsize=(14,7.5),layout="constrained")
    for ax,m,label in zip(axs.flat,["ttft_ms_p50","ttft_ms_p95","ttft_ms_p99","latency_ms_p50","latency_ms_p95","requests_per_second"],
                      ["P50 TTFT (ms)","P95 TTFT (ms)","P99 TTFT (ms)","P50 end-to-end latency (ms)","P95 end-to-end latency (ms)","Requests per second"]):
        for j,c in enumerate(POLICIES):
            vals = [scenario.loc[(n,o,c),m+"_mean"] for n,o in SCENARIOS]
            sd = [scenario.loc[(n,o,c),m+"_sd"] for n,o in SCENARIOS]
            ax.bar(x+(j-1)*.25,vals,width=.23,yerr=sd,capsize=3,label=LABELS[c],color=COLORS[c])
        ax.set_xticks(x,names);format_ax(ax,label)
    handles, labels = axs[0,0].get_legend_handles_labels()
    fig.legend(handles,labels,loc="outside lower center",ncols=3,frameon=False)
    fig.suptitle("Performance by workload and cache policy\nMean of 3 runs; error bars = sample SD",fontweight="bold")
    save(fig,"01_performance_by_workload")
    fig,ax=plt.subplots(figsize=(8.7,4.7),layout="constrained")
    for j,c in enumerate(["B","C"]):
        v=[100*scenario.loc[(n,o,c),"cache_hit_rate"] for n,o in SCENARIOS]
        bars=ax.bar(x+(j-.5)*.34,v,width=.32,label=LABELS[c],color=COLORS[c])
        ax.bar_label(bars,fmt="%.1f%%",padding=3,fontsize=9)
    ax.set_xticks(x,names);ax.set_ylim(0,105);format_ax(ax,"Cached / queried prompt tokens (%)")
    ax.legend(loc="upper center",bbox_to_anchor=(.5,-.18),ncols=2,frameon=False);ax.set_title("Token cache hit rate\nA is undefined because automatic prefix caching is disabled",fontweight="bold")
    save(fig,"02_cache_hit_rate")
    fig,ax=plt.subplots(figsize=(8,3.7),layout="constrained")
    matrix=np.array([[iso.loc[(c,s),"mean_hits"] for s in STAGES] for c in POLICIES])
    im=ax.imshow(matrix,cmap="Blues",vmin=0,vmax=768,aspect="auto")
    for y,c in enumerate(POLICIES):
        for z,s in enumerate(STAGES):
            a=iso.loc[(c,s)]
            ax.text(z,y,f"{a.mean_hits:.0f} tokens\n{int(a.positive_reuse)}/10 reuse",ha="center",va="center",
                    color="white" if a.mean_hits>400 else "#17243b",fontsize=10,fontweight="bold")
    ax.set_xticks(range(4),STAGE_LABELS);ax.set_yticks(range(3),[LABELS[c] for c in POLICIES])
    ax.set_title("Controlled isolation: observed prefix-cache reuse\n10 independent repetitions per policy",fontweight="bold")
    fig.colorbar(im,ax=ax,label="Cached tokens per request")
    save(fig,"03_controlled_isolation")
    fig,axs=plt.subplots(1,2,figsize=(10,4.6),layout="constrained")
    for j,c in enumerate(POLICIES):
        d=t[t.policy==c]
        jitter=np.linspace(-.085,.085,len(d))
        axs[0].scatter(j+jitter,d.auc_matched_faster,s=45,alpha=.8,color=COLORS[c])
        axs[0].scatter(j,d.auc_matched_faster.mean(),marker="D",s=85,edgecolor="black",facecolor="white",zorder=4)
        axs[1].scatter(j+jitter,d.paired_ttft_difference_median_ms,s=45,alpha=.8,color=COLORS[c])
        axs[1].scatter(j,d.paired_ttft_difference_median_ms.median(),marker="D",s=85,edgecolor="black",facecolor="white",zorder=4)
    axs[0].axhline(.5,ls="--",color="#444",lw=1);axs[0].set_ylim(0,1)
    axs[1].axhline(0,ls="--",color="#444",lw=1)
    for ax in axs:
        ax.set_xticks(range(3),[LABELS[c] for c in POLICIES],rotation=12)
    format_ax(axs[0],"Within-run AUC (score = −TTFT)")
    format_ax(axs[1],"Paired median TTFT difference (ms)")
    axs[0].set_title("AUC (diamond = mean)")
    axs[1].set_title("Unmatched − matched (diamond = median)")
    fig.suptitle("Timing distinguishability: five independent runs per policy",fontweight="bold")
    save(fig,"04_timing_distinguishability")
    fig,ax=plt.subplots(figsize=(8.5,5),layout="constrained")
    for c in POLICIES:
        val=overall.loc[c,"ttft_ms_p50_mean"]
        reuse=iso.loc[(c,"tenant2_first"),"positive_reuse"] / 10
        ax.scatter(val,100*reuse,s=120,color=COLORS[c],edgecolor="white",linewidth=1.4,zorder=3)
        ax.annotate(LABELS[c],(val,100*reuse),xytext=(8,10 if reuse==0 else -18),textcoords="offset points")
    ax.set_xlim(overall.ttft_ms_p50_mean.min()-2,overall.ttft_ms_p50_mean.max()+3.5)
    ax.set_ylim(-12,112);ax.set_xlabel("Mean run-level P50 TTFT (ms; lower is better)")
    format_ax(ax,"Cross-tenant reuse observed (%)")
    ax.set_title("Measured cache-isolation vs. performance trade-off\nReuse: controlled T2 first request; performance: 12 matched runs/policy",fontweight="bold")
    save(fig,"05_isolation_performance_tradeoff")
    print(f"Validated {len(p)} performance, {len(i)} isolation, {len(t)} timing summary records.")
    print(f"Saved descriptive tables and figures to {out}")

if __name__=="__main__":
    main()
