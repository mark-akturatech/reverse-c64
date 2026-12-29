// summaries: the callee increments a counter: "transforms +1"
BasicUpstart2(start)
start:  lda #4
        sta counter
        jsr bump
        lda counter
        sta $0400
        rts
bump:   inc counter
        rts
counter: .byte 0
