// state: a store's reach per calling context. `fill` stores through `$fb/$fc` with any Y, and
// its two callers set the pointer to `$4000` and to `$5080`. The join of the two entries knows
// each byte's values but not which low byte goes with which high byte: four bases. The routine
// is run once per context, and the store reaches what each context's pointer says: two bases.
BasicUpstart2(start)
start:  lda #$00
        sta $fb
        lda #$40
        sta $fc
one:    jsr fill
        lda #$80
        sta $fb
        lda #$50
        sta $fc
two:    jsr fill
        rts
fill:   ldy $dc05
        lda #$11
store:  sta ($fb),y
        rts
