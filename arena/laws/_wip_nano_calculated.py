"""Operating-point candidate:70% bandwidth,10% integral cap,25% feedforward."""
from arena.laws.base import register
from arena.laws.ff_pi_acc import FFPiAccLaw


@register("nano_calculated")
class NanoCalculatedLaw(FFPiAccLaw):
    def __init__(self, **kw):
        # (90-62)/(90-50)=.7. Physical s and L come from LawConfig.
        super().__init__(pm_deg=62.0, i_frac=.1, ff_gain=.25, **kw)
