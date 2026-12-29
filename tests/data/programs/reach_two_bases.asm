// state: two stores through a pointer no run can list. At `first` the state knows the pointer:
// `$4000` on one path and `$5000` on the other, so with any Y the store reaches those two
// pages and nothing else (the pointer's `$00` start value is not among them), and the pointer
// itself is still known behind it. `other` is an entry of its own (the snapshot test names
// it): nothing says what the pointer holds there, so `second` goes by the values the program
// stores to the two bytes joined with what they start as: `$00`, `$40`, `$50` for the high
// byte, with Y in 0..7.
BasicUpstart2(start)
start:  lda #$00
        sta $fb
        lda $dc04
        bmi high
        lda #$40
        bne set
high:   lda #$50
set:    sta $fc
        ldy $dc05
        lda #$11
first:  sta ($fb),y
kept:   rts
other:  lda $dc05
        and #$07
        tay
        lda #$22
second: sta ($fb),y
done:   inc $d020
        rts
