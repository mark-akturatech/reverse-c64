// Code an author unrolled, and code that only looks like it (repeated-code). One case per routine.
BasicUpstart2(start)
*=$0810
start:
    jsr sprites
    jsr rows
    jsr bits
    jsr down
    jsr chain
    jsr twice
    jsr voice
    jsr vectors
    jsr shifts
    jsr patched
    jsr middle
    jsr middle_in
    jsr compares
    jsr eight
    jsr slots
    jsr odd_one
    jsr offs
    lda $0608
    and #7
    tax
    jsr dispatch
    rts

sprites:                // eight pairs, a table and a row of registers
    .for (var i = 0; i < 8; i++) {
        lda places + i
        sta $d000 + 2*i
    }
    rts

rows:                   // one instruction, a screen row apart
    ldx #39
    lda #$20
rows_loop:
    .for (var i = 0; i < 10; i++) {
        sta $0400 + 40*i,x
    }
    dex
    bpl rows_loop
    rts

bits:                   // one bit per copy, and all but one
    .for (var i = 0; i < 8; i++) {
        lda $d010
        ora #1 << i
        sta $0340 + i
        and #$ff - (1 << i)
        sta $0348 + i
    }
    rts

down:                   // downwards, in numbers and in addresses
    .for (var i = 0; i < 6; i++) {
        lda #$50 - 8*i
        sta $0365 - i
    }
    rts

chain:                  // each copy leaves for the next one
    .for (var i = 0; i < 5; i++) {
        lda $0600 + i
        beq next
        cmp #$20
        bcs over
        inc $0380
    over:
        sta $0381 + i
    next:
    }
    rts

twice:                  // two copies: nothing shows a stride
    .for (var i = 0; i < 2; i++) {
        lda places + i
        clc
        adc #$10
        sta $0390 + i
        eor #$ff
        sta $0392 + i
    }
    rts

voice:                  // a row of registers with names of their own
    lda #0
    sta $d400
    sta $d401
    sta $d402
    sta $d403
    sta $d404
    sta $d405
    sta $d406
    rts

vectors:                // equal steps through cells with names of their own
    .for (var i = 0; i < 4; i++) {
        lda $0320 + i
        sta $0610 + i
        lda $0620 + i
        sta $0320 + i
    }
    rts

shifts:                 // nothing varies in one instruction
    lda places
    asl
    asl
    asl
    asl
    asl
    asl
    sta $03a0
    rts

patched:                // the operand of one copy is written by the program
    lda places
    sta patch + 1
    .for (var i = 0; i < 2; i++) {
        lda #$10
        clc
        adc places + i
        sta $03a8 + i
    }
patch:
    lda #$10
    clc
    adc places + 2
    sta $03aa
    lda #$10
    clc
    adc places + 3
    sta $03ab
    rts

middle:                 // somebody jumps into the third copy
    .for (var i = 0; i < 2; i++) {
        lda $0600 + i
        eor #$ff
        sta $03b0 + i
        inc $03b8
    }
    lda $0602
middle_in:
    eor #$ff
    sta $03b2
    inc $03b8
    lda $0603
    eor #$ff
    sta $03b3
    inc $03b8
    rts

compares:               // equal steps, places that have nothing in common
    lda $0600
    cmp #1
    beq was_one
    cmp #2
    beq was_two
    cmp #3
    beq was_three
    cmp #4
    beq was_four
    rts
was_one:
    inc $03c0
    rts
was_two:
    dec $03c1
    rts
was_three:
    lda #3
    sta $03c2
    rts
was_four:
    asl $03c3
    rts

eight:                  // the same three instructions eight times: a multiply
    .for (var i = 0; i < 8; i++) {
        asl $03d0
        rol $03d1
        dec $03d2
    }
    rts

slots:                  // two skips in each copy, and a way on to the next one
    .for (var i = 0; i < 4; i++) {
        lda $0630 + i
        beq !skip+
        inc $0640
    !skip:
        lda $0634 + i
        bne !skip+
        dec $0641
    !skip:
        lda $0638 + i
        cmp #$40
        bcc next
        jmp slots_out
    next:
    }
    inc $0642
slots_out:
    rts

odd_one:                // the labels of one copy have uses the others' do not: two skips each
    .for (var i = 0; i < 4; i++) {
        lda $0650 + i
        beq one
        inc $0660
    one:
        lda $0654 + i
        bne two
        dec $0661
    two:
        sta $0658 + i
    }
    rts

offs:                   // the copy's own instructions as data
    .for (var i = 0; i < 4; i++) {
    here:
        lda here
        sta $03d8 + i
        inc $03dc
    }
    rts

dispatch:               // one handler per number, reached through a table and from the one before
    txa
    asl
    tax
    lda handlers,x
    sta $fb
    lda handlers + 1,x
    sta $fc
    jmp ($00fb)
handler: .for (var i = 0; i < 8; i++) {
    entry:
        lda $0600 + i
        bne busy
        jmp done
    busy:
        sta $d001 + 2*i
        inc $03e0
        lda $d012
        cmp #$80
        bcc next
        jmp leave
    done:
        inc $03e1
        jmp leave
    next:
    }
leave:
    rts

places:
    .byte 24, 48, 72, 96, 120, 144, 168, 192
handlers:
    .fillword 8, handler[i].entry
