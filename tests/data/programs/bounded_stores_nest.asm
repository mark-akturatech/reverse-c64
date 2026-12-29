// machine state: bounded stores whose address sets lie inside one another share an entry when
// a state would otherwise hold too many. Seven page-filling loops each leave four nested sets
// (32, 64, 128 and 256 bytes of the page): 28 entries, more than the 24 a state keeps. Sharing
// leaves seven, so the state is not given up and `marker` keeps its value.
BasicUpstart2(start)
start:  lda #$05
        sta marker
        lda #0
        .for (var i = 0; i < 7; i++) {
        ldy #0
!:      sta $4000 + i * $100,y
        iny
        bne !-
        }
after:  lda marker
        sta $d020
        rts
marker: .byte 0
