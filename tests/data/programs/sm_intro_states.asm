// idioms: an intro whose raster handler jumps through `cell`; `next` (called by each state)
// loads the next state from a word table with an index that is only ever incremented. The
// jump and the table loads are in different routines
BasicUpstart2(start)
start:  lda #<s_init
        sta cell
        lda #>s_init
        sta cell+1
        lda #0
        sta idx
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        rts
irq:    jmp (cell)
next:   lda idx
        inc idx
        asl
        tay
        lda list,y
        sta cell
        lda list+1,y
        sta cell+1
        jmp $ea31
s_init: inc $d020
        jmp next
s0:     inc $d021
        jmp next
s1:     dec $d020
        jmp next
s2:     dec $d021
        jmp next
s3:     inc $0400
        jmp next
s4:     inc $0401
        jmp $ea31
idx:    .byte 0
cell:   .word 0
list:   .word s0, s1, s2, s3, s4
