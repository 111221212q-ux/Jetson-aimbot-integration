"""Operator-selected response: bandwidth80%, integral output cap50%."""
from arena.laws.base import register
from arena.laws.ff_pi_acc import FFPiAccLaw


@register("nano_soft")
class NanoSoftLaw(FFPiAccLaw):
    def __init__(self, **kw):
        # (90-58)/(90-50)=.8 scales Kp by .8 and Ki by .8².
        super().__init__(pm_deg=58.0, i_frac=0.5, **kw)
