// vector_tracking: a JMP (vector) whose vector two writers install: both targets
BasicUpstart2(start)
start:  lda $dc01
        and #1
        beq second
        lda #<one
        sta vec
        lda #>one
        sta vec+1
        jmp go
second: lda #<two
        sta vec
        lda #>two
        sta vec+1
go:     jmp (vec)
one:    inc $d020
        rts
two:    dec $d020
        rts
vec:    .word 0
