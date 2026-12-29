// A search of a table that leaves early when it finds a free entry: its bound counts the entries,
// and so does the caller that compares what the search returns with it (index-sets).
BasicUpstart2(start)

start:
    jsr find_free
    cpx #6                  // none was free
    bcs full
    lda #1
    sta slots,x
    jsr first_big
    cpx #6                  // the same number after a routine that has another way out
    bne start
    rts
full:
    lda #6                  // a colour
    sta $d020
    rts

find_free:
    ldx #0
!:  lda slots,x
    bne next
    rts
next:
    inx
    cpx #6
    bcc !-
    rts

first_big:                  // may return without searching: X is then no index of the table
    lda $dc01
    bmi look
    ldx #6
    rts
look:
    ldx #0
!:  lda sizes,x
    cmp #9
    bcs found
    inx
    cpx #7
    bne !-
found:
    rts

slots:
    .fill 6, 0
sizes:
    .byte 3, 1, 4, 1, 5, 9, 2
