// A handler (through $0314: the KERNAL pushed A, X, Y after the CPU's P, PCL, PCH, so PCL is at
// $0105,X and PCH at $0106,X after TSX) stores a constant address into its stack frame: the
// interrupted code resumes at `after`.
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
wait:   jmp wait
after:  inc $d020
        jmp after
irq:    tsx
        lda #<after
        sta $0105,x
        lda #>after
        sta $0106,x
        jmp $ea31
