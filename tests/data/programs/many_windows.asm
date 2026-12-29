// machine state: 26 indexed stores with an unknown index, each to a window of its own
// (`base` to `base+255`, none inside another, two to each 512-cell block). A state keeps 24
// bounded stores; past that the windows fall back to the aligned blocks that hold them (the
// mask an unknown index gave before windows), not to a store to an unknown address: `marker`
// (an image byte no instruction writes) keeps its value.
BasicUpstart2(start)
start:  ldx $dc01
        lda #0
        .for (var n = 0; n < 13; n++) {
        sta $2010 + n * $200,x
        sta $2090 + n * $200,x
        }
after:  lda marker
shown:  sta $d020
        rts
marker: .byte 5
