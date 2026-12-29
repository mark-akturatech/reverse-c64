// machine state: `STA $3DFD,X` with X unknown reaches `$3DFD` to `$3EFC`. The mask of address
// bits of `base + X` spans 1,024 cells (`$3C00-$3FFF`), wider than a bounded store; the window
// is not: `marker` (an image byte no instruction writes, inside the mask, outside the window)
// keeps its value.
BasicUpstart2(start)
start:  ldx $dc01
        lda #0
        sta $3dfd,x
after:  lda marker
shown:  sta $d020
        rts
        * = $3c40
marker: .byte 5
