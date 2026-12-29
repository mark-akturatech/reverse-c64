// state: CLC / BCC always branches, so the fallthrough is infeasible
BasicUpstart2(start)
start:  clc
        bcc over
        .byte $ff, $ff, $ff
over:   rts
