        function scrollToContact(event) {
            event.preventDefault();
            const target = document.getElementById('contact');
            if (target) {
                target.scrollIntoView({ behavior: 'smooth' });
            }
        }

document.addEventListener("DOMContentLoaded", () => {
    const planBasic = document.getElementById("plan_basic");
    const planStandard = document.getElementById("plan_standard");

    const optClean = document.getElementById("opt_clean_headers");
    const optNet = document.getElementById("opt_net_to_gross");
    const optStock = document.getElementById("opt_normalize_stock");
    const optDedupe = document.getElementById("opt_dedupe_sku");

    function applyPlan(plan) {
        if (plan === "basic") {
            // Alap csomag: header + net→bruttó, extra dolgok nélkül
            optClean.checked = true;
            optNet.checked = true;
            optStock.checked = false;
            optDedupe.checked = false;
        }

        if (plan === "standard") {
            // Standard: mindent bekapcsolunk
            optClean.checked = true;
            optNet.checked = true;
            optStock.checked = true;
            optDedupe.checked = true;
        }
    }

    // eseménykezelők
    if (planBasic) {
        planBasic.addEventListener("change", () => {
            if (planBasic.checked) {
                applyPlan("basic");
            }
        });
    }

    if (planStandard) {
        planStandard.addEventListener("change", () => {
            if (planStandard.checked) {
                applyPlan("standard");
            }
        });
    }

    // első betöltéskor is rendezze a pipákat (ha pl. visszatérsz az oldalra)
    if (planStandard && planStandard.checked) {
        applyPlan("standard");
    } else {
        applyPlan("basic");
    }
});