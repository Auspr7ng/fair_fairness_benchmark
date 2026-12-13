"""Metric dictionary: canonical metric names and the patterns that detect them.

To add a metric, append a ``MetricSpec`` to ``METRICS``. Three kinds of pattern
are available, all written as regex *without* word boundaries (the matcher adds
them):

* ``patterns``         - matched case-insensitively. For full names and
                         unambiguous spellings ("mean squared error").
* ``cs_patterns``      - matched case-sensitively. For distinctive acronyms
                         ("BLEU", "mAP", "F1").
* ``context_patterns`` - matched case-sensitively, and in running text only
                         when a number follows ("EM = 85.2", "AP of 41.0").
                         Anywhere in a table they always count. For short or
                         ambiguous acronyms ("EM", "IS", "R2", "AP").

When several patterns overlap in the text, the longest match wins, so
"Top-1 accuracy" is Top-1 Accuracy rather than Accuracy, and "PR-AUC" is not
also counted as AUC.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class MetricSpec:
    name: str
    patterns: tuple[str, ...] = ()
    cs_patterns: tuple[str, ...] = ()
    context_patterns: tuple[str, ...] = ()


# Words that make "precision" mean numeric precision rather than the metric.
_NOT_NUMERIC = "".join(
    f"(?<!{w} )" for w in ("mixed", "half", "floating-point", "double", "single",
                           "numerical", "high", "low", "full")
)

METRICS: tuple[MetricSpec, ...] = (
    MetricSpec("Accuracy", patterns=(r"accuracy", r"accuracies"),
               context_patterns=(r"Acc\.?", r"ACC")),
    MetricSpec("Balanced Accuracy", patterns=(r"balanced[- ]accuracy",),
               cs_patterns=(r"B[Aa]cc", r"bAcc", r"BACC")),
    MetricSpec("Error Rate",
               patterns=(r"(?:classification|misclassification|test|prediction)\s+error(?:\s+rate)?",
                         r"error\s+rate", r"misclassification\s+rate")),
    MetricSpec("Top-1 Accuracy",
               patterns=(r"top[- ]?1\s+(?:accuracy|acc\.?)",),
               context_patterns=(r"Top[- ]?1",)),
    MetricSpec("Top-1 Error", patterns=(r"top[- ]?1\s+error(?:\s+rate)?",)),
    MetricSpec("Top-5 Accuracy",
               patterns=(r"top[- ]?5\s+(?:accuracy|acc\.?)",),
               context_patterns=(r"Top[- ]?5",)),
    MetricSpec("Top-5 Error", patterns=(r"top[- ]?5\s+error(?:\s+rate)?",)),
    MetricSpec("Precision",
               patterns=(_NOT_NUMERIC + r"precision(?!\s*[-–]\s*recall)"
                         r"(?!\s+(?:arithmetic|training|floating|format|loss))",)),
    MetricSpec("Recall",
               patterns=(r"(?<![-–])(?<!we )(?<!to )recall"
                         r"(?!\s+(?:that|the|how|from))(?!\s*@)",)),
    MetricSpec("F1",
               patterns=(r"(?:(?:macro|micro|weighted|sample)[- ]?(?:averaged[- ])?)?f[- ]?(?:1|one)[- ]?(?:score|measure)",
                         r"f[- ]?measure", r"f[- ]?score"),
               cs_patterns=(r"(?:[Mm]acro|[Mm]icro|[Ww]eighted)[- ]?F[- ]?1",
                            r"F[- ]?1[- ](?:[Mm]acro|[Mm]icro|[Ww]eighted)", r"M[ai]-F1",
                            r"F[- ]?1(?!\()", r"F_1", r"F_\{1\}")),  # not the function F1(x)
    MetricSpec("AUC",
               patterns=(r"roc[- ]?auc", r"auc[- ]?roc", r"au[- ]?roc",
                         r"area under (?:the )?(?:roc|receiver operating characteristic)(?: curve)?"),
               cs_patterns=(r"AUC", r"AUROC")),
    MetricSpec("PR-AUC",
               patterns=(r"pr[- ]?auc", r"auc[- ]?pr", r"auprc", r"aupr",
                         r"area under (?:the )?precision[- –]recall(?: curve)?")),
    # mAP (mean over classes/queries) and AP (one class or one threshold) are
    # reported side by side in detection papers; keep them apart. Same for mIoU.
    MetricSpec("mAP",
               patterns=(r"mean average precision", r"mean ap"),
               cs_patterns=(r"mAP(?:@[\d.:\[\]]+|_?\{?\d+\}?)?", r"MAP@\d+")),
    MetricSpec("Average Precision",
               patterns=(r"average precision",),
               cs_patterns=(r"AP(?:50|75|@[\d.]+)", r"AP_\{?(?:50|75|[SML])\}?", r"AP\^\{?\w+\}?"),
               context_patterns=(r"AP", r"AP[SML]")),
    MetricSpec("mIoU",
               patterns=(r"mean\s+(?:intersection[- ]over[- ]union|iou)",),
               cs_patterns=(r"m(?:IoU|IOU)",)),
    MetricSpec("IoU",
               patterns=(r"intersection[- ]over[- ]union", r"jaccard index"),
               cs_patterns=(r"IoU", r"IOU")),
    MetricSpec("BLEU", patterns=(r"bleu score",),
               cs_patterns=(r"(?:Sacre)?BLEU(?:-\d)?",)),
    MetricSpec("ROUGE", patterns=(r"rouge(?:[- ]?(?:1|2|l|lsum|su4))?",)),
    MetricSpec("METEOR", cs_patterns=(r"METEOR",), context_patterns=(r"Meteor",)),
    MetricSpec("CIDEr", cs_patterns=(r"CIDEr(?:-D)?", r"CIDER")),
    MetricSpec("chrF", cs_patterns=(r"chrF(?:\+\+|\+)?",)),
    MetricSpec("Perplexity", patterns=(r"perplexity",), cs_patterns=(r"PPL",)),
    MetricSpec("Exact Match",
               patterns=(r"exact[- ]match(?:\s+(?:score|accuracy))?",),
               context_patterns=(r"EM",)),
    MetricSpec("WER", patterns=(r"word error rate",), cs_patterns=(r"WER",)),
    MetricSpec("CER", patterns=(r"character error rate",), cs_patterns=(r"CER",)),
    MetricSpec("pass@k", patterns=(r"pass\s*@\s*(?:k|\d+)",)),
    MetricSpec("MSE", patterns=(r"mean squared? error",), cs_patterns=(r"MSE",)),
    MetricSpec("RMSE", patterns=(r"root mean squared? error",), cs_patterns=(r"RMSE",)),
    MetricSpec("MAE", patterns=(r"mean absolute error",), cs_patterns=(r"MAE",)),
    MetricSpec("R²",
               patterns=(r"r[- ]squared", r"coefficient of determination"),
               cs_patterns=(r"R²", r"R\^2"),
               context_patterns=(r"R2",)),
    MetricSpec("FID", patterns=(r"fr[eé]chet inception distance",),
               cs_patterns=(r"FID",)),
    MetricSpec("Inception Score", patterns=(r"inception score",),
               context_patterns=(r"IS",)),
    MetricSpec("PSNR", patterns=(r"peak signal[- ]to[- ]noise ratio",),
               cs_patterns=(r"PSNR",)),
    MetricSpec("SSIM", patterns=(r"structural similarity(?: index)?(?: measure)?",),
               cs_patterns=(r"(?:MS-)?SSIM",)),
    MetricSpec("LPIPS", cs_patterns=(r"LPIPS",)),
    MetricSpec("MRR", patterns=(r"mean reciprocal rank",), cs_patterns=(r"MRR",)),
    MetricSpec("NDCG",
               patterns=(r"ndcg(?:\s*@\s*\d+)?",
                         r"normalized discounted cumulative gain"),),
    MetricSpec("Hits@k", patterns=(r"hits?\s*@\s*(?:k|\d+)", r"hit rate")),
    MetricSpec("Recall@k", patterns=(r"recall\s*@\s*(?:k|\d+)",),
               cs_patterns=(r"R@\d+",)),
    MetricSpec("Pearson Correlation",
               patterns=(r"pearson(?:['’]s)?\s+(?:correlation|r|coefficient|corr\.?)(?:\s+coefficient)?",),
               cs_patterns=(r"PLCC",), context_patterns=(r"Pearson",)),
    MetricSpec("Kendall Tau",
               patterns=(r"kendall(?:['’]s)?\s+(?:tau|τ|rank\s+correlation|correlation|coefficient)",),
               cs_patterns=(r"Kendall\s?τ",)),
    MetricSpec("Spearman Correlation",
               patterns=(r"spearman(?:['’]s)?\s+(?:rank\s+)?(?:correlation|rho|coefficient|r)",
                         r"spearman(?:['’]s)?\s+rank"),
               cs_patterns=(r"SRCC",), context_patterns=(r"Spearman",)),

    # --- Fairness: the benchmark's own metrics (src/metrics.py) ---------------
    # PDFs print the difference sign as Greek capital delta (U+0394) or as the
    # increment sign (U+2206); both are accepted, with or without a subscript.
    MetricSpec("Demographic Parity",
               patterns=(r"(?:demographic|statistical)[- ]parity(?:\s+(?:difference|gap|violation|distance|ratio))?",
                         r"Calders[- ]Verwer(?: score| discrimination)?",
                         r"dp[- ](?:gap|difference|violation)"),
               cs_patterns=(r"[Δ∆]\s?_?\{?DP\}?", r"DDP"),
               context_patterns=(r"DP", r"SPD")),
    MetricSpec("Equal Opportunity",
               patterns=(r"equal(?:ity of)? opportunity(?:\s+(?:difference|gap|violation))?",),
               cs_patterns=(r"[Δ∆]\s?_?\{?EOpp?\}?", r"EOpp", r"EqOpp", r"DEO"),
               context_patterns=(r"EOP", r"EOD")),
    MetricSpec("Equalized Odds",
               patterns=(r"equali[sz]ed[- ]odds(?:\s+(?:difference|gap|violation))?",
                         r"equality of odds", r"average odds (?:difference|error)"),
               cs_patterns=(r"[Δ∆]\s?_?\{?EOdds?\}?", r"EOdds?"),
               context_patterns=(r"AOD",)),
    MetricSpec("p%-rule",
               patterns=(r"p[- ]?%[- ]?rule", r"p[- ]rule", r"disparate impact(?: ratio)?",
                         r"four[- ]fifths rule", r"80%[- ]rule")),
    MetricSpec("Predictive Parity",
               patterns=(r"predictive[- ]parity(?:\s+(?:difference|gap|value))?",
                         r"positive predictive value parity", r"PPV parity")),
    MetricSpec("Accuracy Parity",
               patterns=(r"accuracy[- ]parity", r"overall accuracy equality",
                         r"(?:between|across)[- ]group accuracy (?:gap|difference)",
                         r"accuracy (?:gap|disparity)"),
               cs_patterns=(r"[Δ∆]\s?_?\{?Acc\}?",)),
    MetricSpec("AUC Parity",
               patterns=(r"auc[- ]parity", r"(?:roc[- ])?auc (?:gap|difference|disparity)"),
               cs_patterns=(r"ΔAUC",)),
    MetricSpec("Balance for Positive Class",
               patterns=(r"balance for (?:the )?positive class",)),
    MetricSpec("Balance for Negative Class",
               patterns=(r"balance for (?:the )?negative class",)),
    MetricSpec("ABPC",
               patterns=(r"area between (?:the )?probability (?:density )?curves",),
               cs_patterns=(r"ABPC",)),
    MetricSpec("ABCC",
               patterns=(r"area between (?:the )?(?:cumulative|cdf|cumulative distribution) curves",),
               cs_patterns=(r"ABCC",)),

    # --- Fairness: other widely reported metrics ------------------------------
    MetricSpec("Worst-Group Accuracy",
               patterns=(r"worst[- ]group accuracy",
                         r"worst[- ]case group accuracy"),
               cs_patterns=(r"WGA",)),
    MetricSpec("Worst-Group Error", patterns=(r"worst[- ](?:case[- ]?)?group error(?: rate)?",)),
    MetricSpec("Worst-Group Performance", patterns=(r"worst[- ]group performance",)),
    MetricSpec("TPR/FPR Gap",
               patterns=(r"(?:TPR|FPR|true positive rate|false positive rate) (?:gap|difference|disparity)",
                         r"predictive equality")),
    MetricSpec("Counterfactual Fairness",
               patterns=(r"counterfactual(?:ly)? fair(?:ness)?(?: gap| score)?",)),
    MetricSpec("Individual Fairness",
               patterns=(r"individual fairness",)),
    MetricSpec("Theil Index",
               patterns=(r"theil(?:['’]s)? index", r"generali[sz]ed entropy index"),
               cs_patterns=(r"GEI",)),
    MetricSpec("Bias-AUC (BPSN/BNSP)",
               patterns=(r"subgroup auc", r"bias auc"),
               cs_patterns=(r"BPSN", r"BNSP")),

    # --- Rates, correlation, similarity, and other common metrics ---------------
    MetricSpec("True Positive Rate",
               patterns=(r"true[- ]positive[- ]rate", r"sensitivity(?!\s+(?:analysis|stud(?:y|ies)|to)\b)"),
               cs_patterns=(r"TPR",)),
    MetricSpec("False Positive Rate",
               patterns=(r"false[- ]positive[- ]rate", r"fall[- ]out"), cs_patterns=(r"FPR",)),
    MetricSpec("False Negative Rate",
               patterns=(r"false[- ]negative[- ]rate", r"miss rate"), cs_patterns=(r"FNR",)),
    MetricSpec("Specificity",
               patterns=(r"specificity", r"true[- ]negative[- ]rate"), cs_patterns=(r"TNR",)),
    MetricSpec("MCC",
               patterns=(r"matthews(?:['’]s?)?\s+correlation(?:\s+coefficient)?",),
               cs_patterns=(r"MCC",)),
    MetricSpec("Equal Error Rate", patterns=(r"equal error rate",), cs_patterns=(r"EER",)),
    MetricSpec("NLL", patterns=(r"negative log[- ]likelihood",), cs_patterns=(r"NLL",)),
    MetricSpec("Log Loss", patterns=(r"log[- ]loss",)),
    MetricSpec("Cosine Similarity", patterns=(r"cosine similarity",)),
    MetricSpec("MAPE", patterns=(r"mean absolute percentage error",), cs_patterns=(r"s?MAPE",)),
    MetricSpec("Precision@k", patterns=(r"precision\s*@\s*(?:k|\d+)",), cs_patterns=(r"P@\d+",)),
    MetricSpec("Dice Coefficient",
               patterns=(r"dice(?:\s+(?:similarity\s+)?(?:coefficient|score|index))",
                         r"s(?:ø|o)rensen[- ]dice"),
               cs_patterns=(r"DSC",)),
    MetricSpec("Hausdorff Distance", patterns=(r"hausdorff distance",), cs_patterns=(r"HD95",)),
    MetricSpec("KID", patterns=(r"kernel inception distance",), cs_patterns=(r"KID",)),
    MetricSpec("BERTScore", patterns=(r"bert[- ]?score",)),
    MetricSpec("BLEURT", cs_patterns=(r"BLEURT",)),
    MetricSpec("COMET", cs_patterns=(r"COMET(?:-\d+)?",)),
    MetricSpec("MAUVE", cs_patterns=(r"MAUVE",)),
    MetricSpec("SPICE", cs_patterns=(r"SPICE",)),

    # --- Calibration ----------------------------------------------------------
    MetricSpec("ECE",
               patterns=(r"expected calibration error", r"calibration error"),
               cs_patterns=(r"[ACMS]?ECE",)),
    MetricSpec("Brier Score", patterns=(r"brier(?: score)?",)),
    MetricSpec("Calibration Gap",
               patterns=(r"calibration (?:gap|difference|disparity)",
                         r"calibration within groups", r"group[- ]wise calibration")),

    # --- LLM bias and toxicity ------------------------------------------------
    MetricSpec("Toxicity",
               patterns=(r"(?:expected maximum |average |mean )?toxicity(?: score| rate| probability)?",
                         r"toxic(?:ity)? (?:rate|fraction)")),
    MetricSpec("StereoSet",
               patterns=(r"stereotype score", r"language modell?ing score", r"stereoset"),
               cs_patterns=(r"ICAT",)),
    MetricSpec("CrowS-Pairs", patterns=(r"crows[- ]pairs",)),
    MetricSpec("BBQ Bias Score",
               patterns=(r"bbq bias(?: score)?",), cs_patterns=(r"BBQ",)),
    MetricSpec("WEAT / SEAT",
               patterns=(r"(?:word|sentence) embedding association test",),
               cs_patterns=(r"WEAT", r"SEAT")),

    # --- AI safety ------------------------------------------------------------
    MetricSpec("Attack Success Rate",
               patterns=(r"attack success rate", r"jailbreak success rate"),
               context_patterns=(r"ASR",)),
    MetricSpec("Refusal Rate",
               patterns=(r"(?:over[- ]|false )?refusal rate", r"over[- ]refusal")),
    MetricSpec("Harmfulness Score",
               patterns=(r"harm(?:ful(?:ness)?)? (?:score|rate)",
                         r"unsafe (?:response )?rate", r"safety score")),
    MetricSpec("Hallucination Rate",
               patterns=(r"hallucination (?:rate|score)", r"factual(?:ity)? score",
                         r"faithfulness score"),
               cs_patterns=(r"FActScore",)),
    MetricSpec("Truthfulness",
               patterns=(r"truthful(?:ness)? (?:score|rate)", r"truthfulqa")),

    # --- Security and robustness ----------------------------------------------
    MetricSpec("Robust Accuracy",
               patterns=(r"robust accuracy", r"adversarial accuracy",
                         r"accuracy under (?:adversarial )?attack", r"certified accuracy")),
    MetricSpec("Robust Error", patterns=(r"(?:robust|adversarial) error(?: rate)?",)),
    MetricSpec("Certified Radius", patterns=(r"certified radius",)),
    MetricSpec("Membership Inference",
               patterns=(r"membership[- ]inference (?:attack )?(?:auc|accuracy|advantage|success)",
                         r"membership advantage", r"attack advantage"),
               context_patterns=(r"MIA",)),
    MetricSpec("Differential Privacy Budget",
               patterns=(r"privacy budget", r"privacy loss"),
               cs_patterns=(r"ε[- ]?DP",)),
    MetricSpec("Memorization Rate",
               patterns=(r"memori[sz]ation (?:rate|score)", r"extraction rate")),
    MetricSpec("Backdoor ASR",
               patterns=(r"backdoor (?:attack )?success rate",
                         r"trigger success rate", r"poison(?:ing)? success rate")),
    MetricSpec("OOD Detection",
               patterns=(r"fpr\s*@\s*\d+%?\s*tpr", r"fpr95",
                         r"out[- ]of[- ]distribution detection (?:auroc|auc)"),
               cs_patterns=(r"FPR@95",)),
)
