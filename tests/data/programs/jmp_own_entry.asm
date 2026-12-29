// state: `walk` is called with Y = 0 and steps Y by two, but two paths jump back to the
// routine's own entry with Y = 1 (one reloads it, one has a callee set it, as Archon's `$AC70`
// after `JSR $ACDA`): the entry state holds that Y as well, so Y can be odd there and the BNE
// after the AND can go either way
BasicUpstart2(start)
start:  ldy #0
        jsr walk
        rts
walk:   tya
        and #1
        bne odd
        cpy #8
        bcs done
        lda $c000
        beq reset
        cmp #$fe
        beq viacall
        iny
        iny
        jmp walk
reset:  ldy #1
        jmp walk
viacall: jsr sety
        jmp walk
odd:    inc $d020
done:   rts
sety:   ldy #1
        rts
